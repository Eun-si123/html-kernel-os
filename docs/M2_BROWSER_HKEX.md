# M2-UX7-C1 — real in-browser HTMLK → x86-64 HKEX code generation

**Issue #112 stage 2 (a real browser-side native object), bounded and honest.**
The GitHub Pages Worker now produces a genuine x86-64 machine-code image from
the visitor's HTML source. It still does **not** produce an ISO, and it still
cannot put the new image into the guest (see [What is still missing](#what-is-still-missing)).

## Pipeline

```
HTML source (browser editor)
  └─ Pyodide Worker: six byte-identical canonical Python compiler modules   (M2-UX7-A, unchanged)
       ├─ compiler.diagnostics.check_with_c  → real typed diagnostics + x86-64 C
       └─ compiler.ir (canonical typed IR) → scripts/ir_export.py → bounded IR JSON
            └─ site/live/x86.mjs  (real x86-64 encoder + code generator, this stage)
                 └─ 32-byte HKEX container + code page bytes
```

* **One parser.** `site/live/x86.mjs` never parses HTML. It consumes the JSON
  exported from `compiler.ir`, the same front half #118 N0 introduced, and the
  same bytes are used by the offline proof (`scripts/build_browser_hkex.py`).
* **No simulated output.** The module emits instruction bytes; nothing in the
  page, the Worker or the tests prints `M5_C_USER_VALUE=` or any other guest
  marker. Guest output is only ever produced by a real x86-64 CPU (QEMU).
* **Fail closed.** Unknown IR schema versions, statement/expression kinds,
  types, literal ranges, text payloads, frame sizes, branch counts and code
  length are rejected with an explicit `HKX_*` error instead of guessing.

## What the generated image is

| Property | Value |
| --- | --- |
| Container | existing M5-C1 HKEX: `HKEX`, version 1, header 32, code offset 0, length, FNV-1a |
| Code | one position-independent page, 1..4064 bytes, no absolute addresses |
| Memory | only `[rbp+disp]` frames on the user stack page and `[rbp+index*scale+disp]` arrays |
| Calls | internal `call rel32` only; arguments in `rdi/rsi/rdx/rcx`, result in `rax` |
| Syscalls | `int 0x80`, `rax`=id, `rdi`=arg, `rsi`=length (identical to `boot/user_probe.c`) |
| id 0 | stack probe, `rdi == 0x1234`, emitted first in the entry body |
| id 1 | exit status (`<halt code>`), 0..255 |
| id 2 / 4 | unsigned / signed report (u32/u64, i32/i64 bit patterns, sign-extended) |
| id 3 | bounded text: pointer + length inside the code page, printable ASCII ending in `\n` |
| id 99 | protocol-error abort (divide by zero, checked array out of range), then `ud2` |

Language coverage emitted today: `u32/u64/i32/i64` literals and conversions,
`let/set`, `+ - * / %` with the contract's wrapping and truncating-division
rules (`INT_MIN / -1`, `INT_MIN % -1`), unsigned `& | ^ << >>` with
`shift >= width → 0`, comparisons, `and/or/not`, `if/else`, `repeat`, `for`,
`while` with its static cap, `break/continue`, checked zero-initialised arrays
with runtime bounds traps, bounded pure functions (0..4 parameters, nested
calls), text and numeric reports, and `<halt code>`.

Not emitted (rejected or unavailable): structs, modules, recursion beyond the
compiler's own depth budget, floats, and any host/network/file I/O.

## Evidence

| Level | What was actually run | Result |
| --- | --- | --- |
| SOURCE | `site/live/x86.mjs`, `scripts/ir_export.py`, `scripts/build_browser_hkex.py/.mjs` | real encoder + generator, no HTML parsing |
| UNIT (CI) | `tests/test_browser_hkex_backend.py` (7 tests), `scripts/test_browser_hkex.mjs` (5 tests) | pinned image SHA-256 per fixture, determinism, container/checksum negatives, schema negatives, non-user target refusal, mutation changes bytes |
| CPU (optional local) | `scripts/test_browser_hkex_cpu.py` — Unicorn 2.1.4, QEMU's CPU core, with the kernel's exact two-page layout | 5 fixtures executed instruction by instruction; reports/text/exit exact; unmapped absolute access detected |
| DIFFERENTIAL (local) | 300 randomised typed programs (`u32/u64/i32/i64`, `+ - * / % & \| ^ << >>`, division traps) compared against an independent Python model of the language semantics | 300/300 identical on real executed machine code |
| GUEST (CI, `qemu64,+x2apic`) | `scripts/test_browser_hkex_qemu.py`, invoked from the existing TinyCC-proof step: builds the ISO with `--user-app-js-proof`, boots it, and also boots a GCC image of the same source | exact COM1 `M5_F2_USER_TEXT=` / `M5_C_USER_VALUE=` bytes, exit status, exit OK, six frames reclaimed, live shell; GCC and browser images differ in bytes yet give identical guest output; mismatched/tampered images refused before ISO creation |

`--user-app-js-proof` mirrors the existing TinyCC proof: `build_boot.py`
snapshots the HTML, rebuilds the entire HKEX with the browser backend and
refuses to produce an ISO unless every byte matches the supplied image, and it
requires the guarded IDT/TSS + fault-recovery + x2APIC timeout mode. A browser
image therefore cannot inherit the GCC or TinyCC privilege proof.

## Reproduce

```sh
# needs Node.js (18+) on PATH or HTMLK_NODE=/path/to/node
python3 scripts/build_browser_hkex.py \
  --source examples/user-programs/html-tcc-stress.html --out build/stress-browser.hke
python3 scripts/test_browser_hkex_cpu.py          # optional, needs: pip install unicorn
python3 -m unittest tests.test_browser_hkex_backend -v
node --test scripts/test_browser_compiler.mjs     # imports scripts/test_browser_hkex.mjs
```

Native proof (Linux host with the repository's usual gcc/xorriso/qemu/Limine tooling):

```sh
python3 scripts/build_browser_hkex.py --source examples/user-programs/html-message.html \
  --out build/message-browser.hke
python3 scripts/build_boot.py --source examples/kernel.html --out build/browser.iso \
  --exception-idt --tss-ist --romfs-run-console --user-fault-recover --user-timeout \
  --user-app-image build/message-browser.hke \
  --user-app-html-proof examples/user-programs/html-message.html \
  --user-app-js-proof --test-exit
python3 scripts/test_browser_hkex_qemu.py
```

## Public Pages verification (2026-12-12)

The merged build was exercised on the real public page, not only in CI, in
Chromium at `https://eun-si123.github.io/html-kernel-os/live/` after the Pages
deployment of `a90f224`:

1. `/live/x86.mjs` served HTTP 200 and `/compiler/manifest.json` was schema 2
   with the `compiler/ir.py` and `scripts/ir_export.py` supplemental entries.
2. Clicking the opt-in compile button with the default editor template produced
   real C with SHA-256 `c776330a638300731a1a23eeef9a1b68b6b511915d0db5e28e22ff8534c23bfc`
   and the status line `실제 x86-64 HKEX · 이미지 156바이트 · 코드 124바이트 ·
   FNV-1a 58271f4d · SHA-256 7089af04…`.
3. The HKEX download from that page was a genuine 156-byte container: magic
   `HKEX`, version 1, header 32, code offset 0, code length 124, FNV-1a
   `58271f4d` matching its code, SHA-256
   `7089af047c2f6a17e70b53e8762ad8ae27422bafc15f956251c4342469c7adbf` — identical to
   the offline Node/Python build of the same source.

Two defects were found only by this public check, because CI cannot execute
Pyodide or Worker network verification, and both are fixed with regression
tests: the Worker rejected the legitimately empty `compiler/__init__.py` (#169),
and its bootstrap Python glue contained a doubled `\n` escape that made every
compile fail inside `eval_code` (#171). `tests/test_browser_hkex_backend.py` now
compiles all embedded Python glue with CPython and `scripts/test_browser_compiler.mjs`
covers the zero-byte module, so neither can regress silently.

## What is still missing

* **Loading the new image into the guest.** The published guest has no upload
  command and the page cannot build an ISO, so the generated HKEX can be
  downloaded but not yet executed in the browser VM. Issue #112 stage 3 (bounded
  HKEX upload protocol *or* an in-browser ISO9660/El Torito builder) remains
  open, so this stage does **not** claim edited source → new browser-run binary.
* **Source-to-binary attestation for arbitrary images.** The proof compares a
  rebuild of the same source with the same backend; it is not a signature and
  says nothing about hand-crafted HKEX.
* **Security.** The generated code runs with the same bounded Ring3 privileges
  as any HKEX, and untrusted machine code is still not a sandbox.
* **Performance and size.** Code is naive (no register allocation or
  optimisation); the largest in-repo example (`m2-exercises-kernel`) needs
  1146 code bytes of the 4064 available. Peak memory/latency on low-RAM phones
  and the Pyodide CDN trust boundary remain unmeasured, as in M2-UX7-A.
* **Scope of the language.** Anything the front end cannot type-check is not
  compiled, and the backend rejects IR it does not implement rather than
  producing different semantics.

**Relationship to #118.** Issue #118 N2 landed a direct x86-64 emitter for
the **Linux** target (`compiler/native_x86.py`, [N2 backend](N2_NATIVE_BACKEND.md));
it produces host ELF executables and does not target the browser. #118 N3 added
the **Ring3 HKEX packager** for that same emitter ([N3 backend](N3_NATIVE_BACKEND.md)),
which does target the CPL3 container but never the browser. This stage is the
browser-side HKEX path: same typed IR front end, different container and
privilege model. None of them replaces the generated-C backends, and #118 N5
(browser guest execution) stays open.

See [M2_BROWSER_COMPILER_C.md](M2_BROWSER_COMPILER_C.md) for the C-only stage,
[M2_TCC_NATIVE_PROOF.md](M2_TCC_NATIVE_PROOF.md) for the native TinyCC bridge and
[Issue #112](https://github.com/Eun-si123/html-kernel-os/issues/112) for the
remaining acceptance gates.
