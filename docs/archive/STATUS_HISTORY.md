> **ARCHIVED SNAPSHOT — not current truth.** This file preserves the full text of `docs/STATUS.md` as it stood on `main` at `c416230` (2026-12-25), before the documentation reorganization PR. Relative links were rebased for this `docs/archive/` location; wording, PR numbers, SHAs, CI run IDs, byte counts and limitations are unchanged. Current document: [../STATUS.md](../STATUS.md). Archive index: [README.md](README.md).

# HTML Kernel OS — current state

**Baseline:** 2026-11-22, initial public prototype (commit `42d0a9c`). Later commits can change this; always compare with the current default branch and CI. This page records only evidence observed or present in the repository, and should be updated when implementation changes.

| Capability | Baseline status | Evidence / limitation |
| --- | --- | --- |
| Restricted HTML-like grammar parsing | IMPLEMENTED (prototype) | `compiler/htmlk.py`, `tests/test_compiler.py` |
| `<print>` and `<halt/>` C generation | IMPLEMENTED (prototype) | UTF-8 bytes sent to x86 I/O port 0xE9 and COM1 0x3f8; both tested locally in QEMU |
| Freestanding x86-64 object compilation | LOCAL PASS (baseline) | `build/kernel.o` was verified as ELF x86-64 relocatable object locally; CI also compiles sample |
| Parser / static-site tests | LOCAL PASS / CI PASS | 13 source/site Python tests at PR #16; see exact CI revision for new claims |
| Project website source | IMPLEMENTED / DEPLOYED | `site/` is a public Pages site with native x86-64 browser boot lab; not a desktop OS |
| Browser-based x86-64 emulator page | LIVE BOOT PASS (one Chromium/Playwright environment) | Public https://eun-si123.github.io/html-kernel-os/play.html, user-clicked boot loads v64 WASM, receives exact HTML-derived COM1 bytes `Hello from HTML Kernel!\nNative code, not a browser.\n`; no browser console errors in tested session. Mobile and other browsers NOT TESTED |
| Guest CPU in a dedicated Web Worker on both emulator pages (M5-Web-E) | LOCAL BROWSER PASS on an assembled Pages artifact; CI covers the static contracts and installs no browser, so this row is not CI evidence | `site/play.js` and `site/live/live.js` now pass v64's `cpu_worker` option, so the emulated CPU no longer shares the page's thread with the VGA frame, the boot journal and the visitor's input. The worker is not a download: v64 publishes a CPU worker only for its own current build, and that one answers an `init` call expecting an extra MessagePort and fails against the pinned host with `Cannot read properties of undefined (reading 'close')` (reproduced before this change). [build_vendor_cpu_worker.py](../../scripts/build_vendor_cpu_worker.py) rebuilds the matching worker from the same pinned source (v64 `6448e1f`, BSD-2-Clause) with closure-compiler v20210601 and the flags v64's own Makefile pins; `site/vendor/cpu-worker.js` is 902,747 bytes, SHA-256 `d2bbff10…`, whose only build-time edit is Gitleaks' inline allow comment on the ATAPI `atapi_sense_key` lines the generic-key rule misreads, recorded with its source tarball and compiler-jar digests in [cpu-worker.build.json](../../site/vendor/cpu-worker.build.json), and `--check` rebuilds it byte for byte. A blocked worker script is not a dead page: both pages listen for `emulator-error` and relaunch the same image once in their own thread, and M5 Live writes `CPU Worker 없이 페이지 스레드에서 실행` into its boot journal. Measured 2026-12-17 in headless Chromium 159 (Playwright), assembled artifact over loopback, published 4,409,344-byte ISO `6aebe6dd…`, CDP 4x CPU throttle, five boots per mode: boot to `M5_PROMPT>` median 2,812 ms → 1,603 ms, worst single main-thread block 152 → 63 ms, long-task total on the page thread 394 → 63 ms, 16 ms timer lateness p95 61 → 45 ms (`scripts/check_site_browser.py --measure 5 --throttle 4 --measure-only`). Unthrottled the same pair was 1.2–2.1 s against 1.1–1.4 s, and the VGA canvas screenshot of `#screen_container` at the same boot step was pixel-identical in both modes. `scripts/check_site_browser.py` (opt-in) then passed on that artifact: all eight Boot Lab images reached `출력 일치` with `vendor/cpu-worker.js` as the dedicated worker, the blocked-worker boot still reached the COM1 shell and reported the in-thread retry, and the M5 guest ran `run /apps/hello.hke` with `M5_C_USER_FRAMES_RECLAIMED`. `tests/test_vendor_cpu_worker.py` (6 tests) pins the worker digest, the classic-script shape, the pairing with the pinned `libv86.mjs` (including the asset fetcher's own pin), both pages' options and the single-retry bound. NOT TESTED: real phones, Safari, Firefox, physical hardware, a guest under sustained load, and the browser-compiler→HKEX guest path under `--compiler` (that suite run needs the Pyodide CDN). Multicode `cpu_cores` still needs cross-origin isolation, which GitHub Pages cannot send. |
| M2 numeric variables and control flow (first slice) | LOCAL + CI QEMU PASS / Browser M2 PASS | compiler/language.py and compiler/htmlk.py; typed u64 variables, + - * expressions, bounded repeat, if comparisons, numeric print; examples/math-kernel.html booted with expected output; PR #18 CI run 45033324433 PASS, browser math demo also read exact COM1 output on Pages run 45033402277. Function and numeric type evidence are below; this first slice had no arrays, and memory APIs remain NOT IMPLEMENTED — checked local arrays are covered by the merged PR #37 row below and value structs by the `<struct>` row below |
| M2 reusable pure u64 functions | LOCAL + CI + BROWSER BOOT PASS | Pure typed u64 functions (0..4 parameters), nested calls, forward definitions, recursion/depth/work checks. `scripts/test_functions.py` real Linux + QEMU original/modified output and negative controls pass; merged PR #20 CI push run 45035430468 and PR run 45035455198 SUCCESS. Main CI 45035522696 SUCCESS; Pages build+deploy 45035522693 SUCCESS. Connected Chromium/Playwright selected `functions` on public play.html and received exact COM1 bytes `Functions in HTML Kernel!\n13\n17\nfunction PASS\n10\n12\n`; console 0 errors. Other browsers/mobile and physical hardware NOT TESTED |
| M2 scoped function bodies | LOCAL + CI + BROWSER BOOT PASS | `compiler/function_codegen.py`: lexical variable scopes, nested `let`/`set`, bounded `if`/`repeat`, mandatory final typed return, nested early returns, no global state or function I/O. `scripts/test_scoped_functions.py`: real QEMU + Linux original/modified results (25,10 vs 22,10), missing return/scope/wrong-output rejection PASS. PR #23 CI run `45037302129` SUCCESS; main CI `45037413551` SUCCESS; Pages deploy `45037413559` SUCCESS. Public Chromium/Playwright selected `scoped`, booted actual x86-64 ISO, read exact COM1 `Scoped functions in HTML Kernel!\n25\n10\nscoped function PASS\n`; 0 console errors. Mobile/other browsers and physical hardware NOT TESTED |
| M2 if/else conditional branches | LOCAL + CI + BROWSER BOOT PASS | At most one final `<else>` per `<if>`, nested branch codegen and function lexical scopes/early returns. `scripts/test_else.py` actual native QEMU BIOS + Linux changed-source outputs (`8`→`9`) and negative controls PASS; `tests/test_else.py` parser/bounds/scope/filename tests PASS. PR #25 CI run `45039571823` SUCCESS; merged main CI `45039645315` SUCCESS and Pages build/deploy `45039645280` SUCCESS. Public Chromium/Playwright selected `branches` and booted real ISO: COM1 `HTML if/else native!\nelse branch PASS\n8\n17\n222\nnested PASS\nnested PASS\n`, correct UI status, console 0 errors. Mobile, other browsers and physical hardware NOT TESTED |
| M2 u32/u64 typed integers and explicit conversions | LOCAL + CI + BROWSER BOOT PASS | Shared type checking and codegen in `compiler/language.py`, `compiler/function_codegen.py`, `compiler/htmlk.py`: u32/u64 variables, typed params/returns, modulo-2^32 u32 operations, explicit `u32(x)` truncation and `u64(x)` widening, rejection of mixed widths. `tests/test_u32.py` edge/negative/legacy checks; `scripts/test_u32.py` real QEMU BIOS + unprivileged Linux original/mutated exact output, wrong-output and type rejection PASS. PR #27 runs `45041369875` and `45041410553` SUCCESS, main CI run `45041538665` SUCCESS, Pages run `45041538640` SUCCESS. Public Chromium/Playwright selected `u32` and booted actual kernel ISO; COM1 `Native u32 types in HTML Kernel!\n4294967295\n0\n1\n4294967295\n4294967296\ntyped PASS\n`, correct success UI, 0 console errors. Mobile/other browsers/real hardware NOT TESTED |
| M2 signed i32/i64, unsigned bitwise and repeat break/continue | LOCAL + CI + BROWSER BOOT PASS | `compiler/numeric_types.py` uses unsigned arithmetic and range-safe conversion to avoid C signed-overflow UB; `language.py`/codegens enforce signed widths, explicit conversions, unsigned-only bitwise/overshift behavior, loop exits and signed decimal output. `tests/test_signed.py`, `tests/test_bitwise.py`, `tests/test_loop_control.py` cover negative cases; `scripts/test_signed_bits.py` original/mutated real Linux+QEMU BIOS boot/negative controls/UBSan -O0/-O3 PASS. Independent Python arithmetic oracle **464 cases** matches GCC -O0/-O3 UBSan. PR #29 CI runs `45043311224`, `45043344382` SUCCESS; merged main CI `45043441128` SUCCESS; Pages build+deploy `45043441311` SUCCESS. Public Chromium/Playwright chose `signed`, booted actual ISO, received exact COM1 signed min/max, bitwise and loop outputs ending `typed signed and loop PASS`, UI success and 0 console errors. Mobile/other browsers/physical hardware NOT TESTED |
| M2 bounded conditional while (merged PR #35) | PR CI + QEMU + Linux PASS; main CI `45091509427` SUCCESS, Pages workflow SUCCESS | `<while test="..." max="0..64">` in onboot and typed functions, dynamic guard/early exit with static cap, scoped locals, break/continue, conservative function/guard cost checks. New unit+negative tests and `scripts/test_while.py` verified original/mutated Linux output and real QEMU BIOS boot with stale-output negative control. CI builds a standalone ISO. Browser boot of this new example, UEFI, physical PC NOT RUN; PR #35 merged as `75902bf9`. |
| M2 typed integer division/remainder (merged PR #36) | PR CI `45091186125` and main CI `45091612981` SUCCESS | `compiler/language.py`, `numeric_types.py`, `htmlk.py` implement four integer widths, zero-literal compile rejection, runtime zero fault (Linux stderr and exit 65; QEMU debugcon/COM1 marker and test exit 35), defined signed-minimum/-1 behavior. `scripts/test_division.py` verified original/mutated native Linux and real BIOS QEMU output, zero-fault negative controls and UBSan -O0/-O3. Independent Python arithmetic oracle `scripts/test_division_oracle.py` verified **512** signed/unsigned quotients and remainders under GCC -O0/-O3 UBSan. CI also builds the separate division ISO. PR #36 merged as `a6a29c7`; new example browser boot, UEFI, physical PC and performance benchmarking NOT RUN. |
| M2 checked local arrays and five learner exercises (merged PR #37) | PR CI `45092438735` and main CI `45092578504` SUCCESS | Zero-initialized 1..64 integer arrays, up to 16 declarations, typed indexed stores/loads, function lexical scopes, literal out-of-bounds compile rejection, computed out-of-bounds runtime trap. `tests/test_arrays.py` positive/negative grammar cases; `scripts/test_arrays.py` verified original/mutated Linux and real QEMU BIOS output, Linux exit 66 and QEMU exit 37 on dynamic bounds failure. `scripts/test_m2_gate.py` executed five beginner exercises (precedence, summation, factorial, signed branch, checked array maximum) in Linux/QEMU with source mutation and negative controls. CI builds standalone ISO/ELF. This is *not* an external novice study, native performance benchmark or real hardware memory isolation proof; browser/UEFI/physical boot for new examples NOT RUN. |
| M2 static file modules (M2-UX19) | LOCAL PASS: one composed document, artifact identical to the single-file program | `compiler/modules.py` resolves `<import path="./lib/math.html"/>` before parsing: each module is a function fragment spliced in document order, once, and the unchanged canonical front end parses the composed text exactly once. `tests/test_modules.py` (42 tests) proves nested/repeated/diamond imports, generated C for kernel/Linux/Ring3 and the native `.text`/code sections **byte-identical** to the same program written in one file, a diagnostic reported at `lib/bad.html:2:3` inside the module, and every refusal: malformed or misplaced declaration, missing file, absolute path, `..` escape, symlinked file and directory, non-UTF-8 module, program-as-module, module without exports, circular chain, duplicate function across modules and between application and module, module count, nesting depth, and an in-memory source with no file path. `htmlk check/build/run --native` and `htmlk fmt` operate on module files (imports are preserved, never expanded); `examples/modules/app.html` prints 25 and 109 through a nested import. Executing the resolved kernel/Ring3 artifact in QEMU is the existing `scripts/test_native_*.py` path and is not re-run here — the byte-identical artifacts are those programs. Qualified names, versioning, visibility, conditional imports, separate compilation and a package registry are NOT IMPLEMENTED. |
| HTMLK standard library `examples/stdlib/`, the tested `library_bundle` target row, and describe/contract drift fixes | LOCAL PASS: every exported function executed on the direct Linux ELF (a real host process) and as a Ring3 HKEX on the kernel's two-page layout under Unicorn, each value compared with an independently derived oracle; the PR and merged-main workflows are the CI evidence for this change | `examples/stdlib/bits.html` exports the u64 word operations a bitset wider than 64 flags needs (`bit_word`, `bit_mask`, `bit_test`, `bit_set`, `bit_clear`, `bit_flip`, `popcount`, `bitset_flags`, `rotl`, `rotr`) and `examples/stdlib/numeric.html` the clamping and integer helpers the language does not spell (`min_u`/`max_u`/`min_i`/`max_i`, `abs_i`, `clamp_u`/`clamp_i`, `div_ceil`, `is_pow2`, `next_pow2`, `log2_u`, `sat_add_u`/`sat_sub_u`). They are ordinary function-fragment modules, so no second language, no new Phase and no compiler change: `examples/stdlib/prime-flags.html` sieves 0..127 with two u64 words through `<import>` and prints `31 1 2 10 15 128` then `stdlib ok`. `tests/test_stdlib.py` (23 tests) accepts both modules as fragments on all three targets, refuses the shapes a module cannot export (`<struct>`, a top-level `<let>`, a root — all `HK230_IMPORT`) and the array parameter that keeps array algorithms in the program, then runs every case plus three loop-carried invariants (`rotr(rotl(x,k),k) == x`, `bit_set`/`bit_clear` round trip, `popcount(x) + popcount(~x) == 64`) with exact values, emits generated C for linux/kernel/Ring3, builds the direct kernel ELF64 object, exports the browser IR, and bundles `examples/stdlib/library-app.html` with `bits.html` into the 3072-byte (at this revision) document that fits the `/live/` editor and prints `64 1 2 100` and `library ok`. `docs/TARGET_PARITY.md` gains a `library_bundle` row (`full` on Linux/Kernel/Ring3, `bounded` on Browser by the 4096-byte editor input that `site/live/editor.mjs` owns) that `tests/test_target_parity.py` re-derives by compiling a real bundle for every file target, executing it as a direct Linux ELF, and reading that editor constant; the same file's stale claim that struct comparison, struct parameters and struct returns are unimplemented is corrected (`struct_equality` is `full` everywhere and struct values are `HK213_STRUCT_VALUE` on the IR/native/browser path), and `docs/M2_LANGUAGE_CONTRACT.md` / `docs/LANGUAGE_HUMAN_AGENT.md` no longer call a module "the same shape a bundle library takes" without the difference the CLI enforces (`bundle` refuses `<import>` in a library with `HK230_IMPORT`). `describe()` now publishes the declarations the parser never sees (`declarations.import` with its parents, attributes, 16-file/4-level/200-byte bounds) and `tag_aliases` (`<elif>`), and states that an array is never a function parameter; the published grammar stays under its 16 KiB bound (10,740 bytes). **NOT RUN in this container:** no gcc/ld/readelf, Node or QEMU, so the host-`gcc` cases (the same cases and the demo compiled with `-std=c11 -O2 -Wall -Wextra -Werror` and executed) and the Node-built browser HKEX skip locally and run on CI, and no ISO/QEMU boot runs here; the `.text`/report evidence above is the direct machine-code path. Physical hardware NOT RUN.
| M2 value structs (`<struct>`, merged PR #205) | PR #205 CI run `49079533915` and merged main CI run `49080548463` SUCCESS; merged as `d22675f` | `compiler/language.py` declares 1..8 integer fields (`u32`/`u64`/`i32`/`i64`), at most 16 structs per program, and `<let name="p" type="Point"/>` zero-initialises one struct value; `p.x` reads and `<set name="p.x" value="..."/>` writes are checked with the same scalar types, conversions and wrapping rules in `onboot`/`main`, nested blocks and typed functions. `compiler/htmlk.py`, `compiler/function_codegen.py`, `compiler/ir.py` and `compiler/native_x86.py` give the generated C and the direct x86-64 backend one field layout (one 8-byte canonical slot per field). `tests/test_structs.py` covers the accepted surface, 27 rejection cases with identical positioned diagnostics on both paths, IR structure and real host-process execution of the direct image; `examples/structs-kernel.html` prints its recorded output. When a host `gcc` exists (CI) the generated C for the corpus is compiled and compared with the direct image, including a divide-by-zero fault. CI executed those differential cases and the full QEMU/ISO suite on the merged tree. Struct parameters/returns, pointers, whole-struct assignment, heap allocation remain NOT IMPLEMENTED; the browser IR/`site/live/x86.mjs` encoding of structs was added in M2-UX22 (row below). QEMU boot of the new example itself and physical hardware NOT RUN in this row. |
| M2 target parity (M2-UX22, merged PR #215) | PR #215 CI `49088714698` SUCCESS at `a3ea458` (769 tests, including the real CPL3 `BROWSER_HKEX_QEMU_PASS struct` and `BROWSER_HKEX_GCC_PARITY_PASS struct` steps); merged as `538f963`. That commit's own main push run was cancelled under the workflow's `cancel-in-progress` group by the next docs merge, so a full `workflow_dispatch` validation `49090395033` was run on main `f14a7f4` — `test` job SUCCESS (769 tests, same struct CPL3 and GCC-parity passes) — and Pages `49089899231` deployed `538f963` SUCCESS. The deployed `/live/` page was then driven in a real Chromium session: the default template produced the pinned C `c776330a…` and HKEX 156 bytes / FNV `58271f4d` / SHA-256 `7089af04…`, and a struct program produced `struct htmlk_struct_Point { … }` plus HKEX 240 bytes / FNV `6936cff9` / SHA-256 `35ab3856…` with a decoded `struct_decl`/`set_field` listing — the manifest rejection that preceded this PR is gone | `docs/TARGET_PARITY.md` records one feature × target matrix (Linux, Kernel, Ring3 HKEX, Browser `/live/`) and `tests/test_target_parity.py` re-derives it: every `full`/`bounded`/`ring3`/`none` cell is compiled for its target, every refusal must carry the documented code (`HK210_USER_TARGET`, `HK211_TARGET`, `HK230_IMPORT`), and the document is parsed so it cannot drift from the tested matrix. Two real gaps were closed: (1) the published Worker bundle now lists all **seven** canonical modules including `modules.py` — `compiler.diagnostics` imports it, so the previous six-file list failed the manifest check and the public `/live/` compiler stopped with "지원하지 않는 컴파일러 소스 명세" (verified against the deployed `compiler/manifest.json`); a regression test now compares both lists. (2) `scripts/ir_export.py` and `site/live/x86.mjs` now encode/lower value structs (declaration, checked field read, field write) in the same one-8-byte-slot-per-field layout as the C and native backends, with out-of-range indexes failing closed (`HKX_IR`/`HKX_TYPE`). Evidence: `examples/user-programs/html-struct-report.html` executes its browser-built HKEX on the Unicorn CPU oracle (reports `-21`, `4294967295`, `-1`, `0`, `6`) and is a new `struct` mode in `scripts/test_browser_hkex_qemu.py` (real CPL3, browser vs GCC image parity). **NOT RUN here:** full QEMU/ISO CI and the public Pages re-check happen on the PR/main workflows; browser `modules` stay refused by design (no file system in a single-document editor). |
| Agent-facing near-limit diagnostics, pre-flight brief, and five-language comparison pilot (merged PR #223) | Merged as `dda2860`; PR CI `49099881624` (test job, every step including QEMU boot SUCCESS), `49099881590` CodeQL, `49099881806` Gitleaks SUCCESS; merged main CI `49101335709` `test` SUCCESS, `49101335624` `build` and Pages `deploy` SUCCESS, `49101335582` CodeQL, `49101335671` Gitleaks, `49101335635` agent standards SUCCESS | `compiler/language.py` and `compiler/ir.py` now name the request in near-limit refusals (`array length … (got '101')`, `for … (from=2 to=100 spans 99, 35 over the limit)`, `array index 9 … (valid indexes are 0..3)`, worst-case static work/output), and `compiler/diagnostics.py` gives them codes and reparative hints instead of `HK100_COMPILE` with no hint: `HK301_BOUNDS` with the headroom plus a two-u64-word bitset or a two-loop split, `HK202_TYPE` for a comparison stored or printed (the `<let flag 0>`/`<if><set flag 1>` recipe) and for a bare number in `test=`, `HK102_ATTRS` for `<set>` on an indexed element, `HK105_TEXT` for `<print value>` with child text, and `HK201_EXPR` that splits several numbers in one attribute. `htmlk describe --brief` (`--json` too) prints one screen from the compiler's own constants — array/loop/step/output limits, the condition-versus-number boundary, three entrypoints and three patterns the tests compile **and run**. Grammar, limits and checks are unchanged. `agent-evals/comparison/` and `scripts/eval_language_comparison.py` add a model-agnostic harness (six stdout-only tasks, one prompt shape, one attempt budget, one extraction rule) for HTMLK, Python, C, C++ and Rust plus 30 reference programs that `--verify-references` compiled and ran. One recorded run with Qwen2.5-Coder-0.5B-Instruct Q4_K_M (llama.cpp, greedy, seed 20261213) measured HTMLK 1/6 first-attempt compiles and 1/6 solved against C 5/6 and 3/6, Python 6/6 and 1/6, Rust 5/6 and 1/6, C++ 3/6 and 0/6; HTMLK's failures were syntax-level, and a re-run after two new hints left every failing second attempt byte-identical. `tests/test_agent_diagnostics.py` (18) and `tests/test_language_comparison.py` (13) pin the codes, counts, hints, brief patterns and harness accounting. **This is not a language benchmark or usability study**: one 0.5B model, one seed, one trial per cell, six tasks, unequal reference lengths, no sandbox isolation on that host, and no ranking claim — `docs/AGENT_LANGUAGE_COMPARISON.md` §6 lists all limitations. |
| M2-UX21 switch and struct members | Original C and IR support merged in #216 (`f9b2c5b`, PR CI `49090654634`). Direct N2/N3/N4 follow-up verified locally. | Linux ELF and GCC agree on the [example](../../examples/switch-structs-kernel.html). BIOS QEMU produced identical kernel debugcon bytes and exit 33. A smaller Ring3 program produced the same five reports in both paths. See [reproduction](../M2_SWITCH_STRUCTS.md#evidence-and-reproduction). |
| M2-UX23 value structs that cross a function boundary (generated-C path) | Squash-merged as `a474d98`. PR #252 CI `49187453191` `test` job SUCCESS (998 unit/static-site tests, including the gcc-executed `tests/test_struct_values.py` cases, plus the whole QEMU/ISO suite), CodeQL `49187453268`, Gitleaks `49187453379` and Agent standards `49187453226` SUCCESS. Merged-main push validation `49189536907` `test` job SUCCESS (998 tests), CodeQL `49189536940`, Gitleaks `49189536858`, Agent standards `49189536947` and Pages `49189536942` SUCCESS. The local suite's failure set before the merge was byte-identical to `origin/main` in the same gcc-less container, so no environment failure was hidden. | `returns="Point"` returns one value struct by value; `<let type="Point" value="source"/>`, `<set name="a" value="source"/>` and `<set name="pts[i]" value="source"/>` copy one whole struct value from a struct variable, a struct array element or a struct-returning call. `compiler/htmlk.py` and `compiler/function_codegen.py` emit the canonical aggregate copy (`struct htmlk_struct_Point`) for linux/kernel/Ring3 generated C, and every misuse is one positioned diagnostic. The typed IR and the direct N2/N3/N4 backends refuse a whole struct value with the new named code `HK213_STRUCT_VALUE` (`compiler/ir.py`), documented in `docs/TARGET_PARITY.md`, `docs/NATIVE_BACKEND.md`, `docs/M2_LANGUAGE_CONTRACT.md` and `htmlk explain HK213_STRUCT_VALUE`; no guessed aggregate ABI exists on that path. `compiler/diagnostics.py`'s grammar notes now state exactly what is implemented (struct parameters, returns and whole copies; no literal, pointer or comparison), which closes issue #242 and is re-published through `scripts/build_public_language_grammar.py`. Browser HKEX and QEMU execution of a whole struct value NOT RUN (refused by name); physical hardware NOT RUN. |
| M2-UX24 nested value structs | Squash-merged as `c71a788`. PR #258 head `4e486a6` passed `Validate prototype` `49199768787` (`test` job 11m31s, including the QEMU/ISO steps that now boot the new kernel and Ring3 examples), `Analyze (python/c-cpp/javascript-typescript/actions)` `49199768748` with CodeQL `151354616298`, Agent standards `49199768761`, Gitleaks `49199766988` and dependency review `49199768784`. Merged-main `Validate prototype` `49201462064` `test` job SUCCESS on `c71a788`, with CodeQL `49201462108`, Gitleaks `49201462040`, Agent standards `49201462092` and Pages `49201462048` SUCCESS. Two earlier PR-head runs (`49198001669` at `062b5a5`/`9b6656a` history and `49198631983` at `4ccda31`) failed only because the N4/N3 boot proofs keep explicit example corpora and refuse to run when a new `examples/*-kernel.html` or `examples/user-programs/*.html` file is absent; both lists were extended before `4e486a6`. The local suite's failure set before the merge was byte-identical to `origin/main` `0e1a0c8` in this container, so no environment failure was hidden. | A `<field type="Point">` may name another declared struct. `flatten_structs` (compiler/language.py) expands the nesting once to one 8-byte slot per integer field, named by its dotted path, so `r.tl.x` is slot 2 of a four-slot `Rect` and the row stride of `Rect[]` is four; generated C emits `htmlk_f_tl__x`, the IR `StructType` lists `tl.x`, and `site/live/x86.mjs` accepts the dotted field name with the same slot, index and stride. Limits after expansion: 8 slots, 4 nesting levels, 16 structs; a member of an undeclared struct, a struct cycle (chain in the message), a path through an integer field, more than eight slots and two paths that flatten to one slot name are positioned refusals that both front halves produce identically, and a whole nested member value keeps the `HK213_STRUCT_VALUE` gap. `examples/nested-structs-kernel.html` prints `6, 11, 5, 8, 15, 0, nested ok` from host `gcc -Werror` and byte-identically from the direct Linux ELF; `examples/user-programs/html-nested-struct-report.html` built by the browser backend reports `10, 27, -2` on Unicorn with the kernel's two-page layout. `tests/test_nested_structs.py` adds 19 tests. **BIOS QEMU, CPL3 guest and physical hardware NOT RUN for the new examples.** See [M2 nested structs](../M2_NESTED_STRUCTS.md). |
| M2-UX25 a whole nested member is one value (generated-C path) | Squash-merged as `c28974f`. PR #264 head CI `Validate prototype` `49212689281` SUCCESS (`test` job 10m59s, including the whole QEMU/ISO suite, the gcc-executed `tests/test_nested_struct_values.py` cases and every scripts/docs check), with CodeQL `49212689213`, Gitleaks `49212689279`, Agent standards `49212689602` and dependency review `49212689184` SUCCESS. That commit's own main push run `49214455300` was cancelled under the workflow's `cancel-in-progress` group by the next two parallel merges (`a82e4d1`, `beba5a3`), so merged-main CI is evidenced by `Validate prototype` `49216057502` on main `8d5a027` — a commit that contains this squash — `test` job SUCCESS, with CodeQL `49216057475`, Gitleaks `49216057495`, Agent standards `49216057540` and Pages `49216057469` SUCCESS. The local suite's failure set before the merge was byte-identical to `origin/main` `8be8f33` in this container, so no environment failure was hidden. | `r.tl` (a member whose type is another declared `<struct>`) is one value of that struct type: it is a copy source for `<let type="Point" value="r.tl"/>`, `<set name="q" value="r.tl"/>`, `<set name="pts[i]" value="r.tl"/>`, a `Point` parameter and `<return>`, and a copy target for `<set name="r.tl" value="…"/>` and `<set name="rects[i].br" value="…"/>`, from a struct variable, a struct array element, a struct-returning call or another whole nested member at any accepted depth. Generated C carries each copy with one `static inline` gather helper (member slots to value) and one scatter helper (value to member slots) per nested member, both built from the same flattened slot table, so no backend grows a second aggregate shape, the parent lvalue and its one bounds guard are named once per copy, a helper nobody uses cannot break `-Werror`, and value semantics hold in both directions. The typed IR, the direct N2/N3/N4 machine code and the browser refuse a whole nested value by name (`HK213_STRUCT_VALUE`), the same documented gap every whole struct value has. `tests/test_nested_struct_values.py` adds 16 tests (helper shape, one guarded index per copy, all three C targets, eleven positioned refusals, HK213 on the IR side, and one host `gcc -Werror` program that prints recorded bytes); `tests/test_nested_structs.py` moves its whole-value cases from refusal to "C carries it, IR names it" and states the contract in `describe()`. **BIOS QEMU, CPL3 guest and physical hardware NOT RUN.** See [M2 nested structs](../M2_NESTED_STRUCTS.md#m2-ux25--a-whole-nested-member-is-one-value). |
| M2-UX26 struct equality and a call result as a struct value | Squash-merged as `8451f7f`. PR #268 head CI `Validate prototype` `49222207497` `test` job SUCCESS (12m44s, including the whole QEMU/ISO suite, the gcc-executed `tests/test_struct_equality.py` cases and every scripts/docs check), with CodeQL `49222207519`/`151426476799`, Gitleaks `49222207463`, Agent standards `49222207455` and dependency review `49222207458` SUCCESS. Merged-main push run `49224051600` `test` job SUCCESS on `8451f7f` (11m13s), with CodeQL `49224051526`, Gitleaks `49224051541`, Agent standards `49224051688` and Pages `49224051621` SUCCESS. The local suite's failure set before the merge was byte-identical to `origin/main` `5e536dd` in this container (the same four AddressSanitizer/ulimit failures), so no environment failure was hidden. | `a == b` and `a != b` compare two values of **one declared struct type** in every condition (`<if>`, `<while>`, `<elseif>`, `and`/`or`/`not`), and a struct is still never a number: an ordering comparison, a mismatched pair (`struct Point` vs `struct Mix`, or a field vs a whole value) and a stored or printed result are each one positioned refusal both front halves produce identically. Equality is defined on the canonical 64-bit slots every field write already stores, so two values are equal exactly when every slot is bit-identical. Generated C emits one `static inline` `htmlk_struct_eq_<Struct>` helper per declared struct comparing one slot per integer field (a nested struct by its dotted names, in declaration order) and makes exactly **one** helper call per comparison with two by-value arguments, so a struct-returning call or a whole nested member is built once, a struct array element keeps its one bounds guard, and no aggregate ABI or `memcpy` appears; kernel, Linux and Ring3 generated C all carry it, and a struct nobody compares cannot break `-Werror`. `same(p, make(i64(-7), i64(0)))` now passes a returned struct straight into a struct parameter. The typed IR lowers the same comparison to `and` of per-slot `CompareIR` (`or` of `!=` for inequality) over `FieldIR`s, so there is **no new IR node and no change to `compiler/native_x86.py` or `site/live/x86.mjs`**: the direct Linux ELF and the browser-built HKEX print the same bytes as the generated C for the same source (host `gcc -Werror` and direct ELF byte-identical; browser HKEX reports `1, 7, 4294967296, 7, 1, 9` and `struct equality` on Unicorn, and an eight-slot struct — the documented maximum, eight slot comparisons, the browser IR's boolean-operand bound — reports `1, 2`). Because that IR addresses slots only through a struct variable, a struct array element, a call result or a whole nested member operand is refused there by name (`HK213_STRUCT_VALUE`) instead of lowering a different comparison: `htmlk check --native` reports HK213 for the same source that `htmlk build` compiles. `describe()` states the rule, `docs/TARGET_PARITY.md` adds a `struct_equality` row (`full` on Linux, Kernel, Ring3 and Browser) that the parity test re-derives by compiling the fixture for every target, and `tests/test_struct_values.py`'s note assertion moves from "no comparison" to the implemented rule. **BIOS QEMU, CPL3 guest and physical hardware NOT RUN.** See [M2 struct equality](../M2_STRUCT_EQUALITY.md). |
| M2-UX27 a real `bool` type on every backend | Squash-merged as `9120181` (PR #277 head `4601720`). PR CI: `Validate prototype` `49383545350` `test` job SUCCESS (16m02s, including the whole QEMU/ISO suite, the gcc-executed `tests/test_bool_type.py` cases and every scripts/docs check), with CodeQL `151988889908` (`49383545283`), Gitleaks `49383540093`, Agent standards `49383545337` and dependency review `49383545245` SUCCESS. That commit's own main push run `49387657381` was cancelled under the workflow's `cancel-in-progress` group by the next parallel merge, so merged-main CI is evidenced by `Validate prototype` `49392376141` on main `66651c8` — a commit that contains this squash — `test` job SUCCESS (21:05-21:19Z), with CodeQL `49392375799`, Gitleaks `49392376114`, Agent standards `49392376123` and Pages `49392375863` (build + deploy) SUCCESS. The PR was rebased onto `5b0ae9a` (#276) before merge; the local suite's failure set was byte-identical to `origin/main` in this container (the same four AddressSanitizer/ulimit failures), so no environment failure was hidden. | `bool` is a declared value type beside the four integers: `type="bool"`, `params="ok:bool"`, `returns="bool"` and `<field type="bool">` (read `p.ok`, write `<set name="p.ok">` or `<set name="pts[i].ok">`), the literals `true`/`false` (both reserved names), and a comparison result or a stored flag stored through `<let>`, `<set>`, `<return>` and a bool argument. A stored flag is a condition: `test=...`, `<while test>`, `and`/`or`/`not`, and `==`/`!=` between two conditions (ordering is refused). One canonical 8-byte slot holds 1 or 0 — the slot a struct field already uses — so generated C emits `uint64_t`/`UINT64_C(1)`, the typed IR carries `Type.BOOL` (a 1/0 `LiteralIR`; a flag-to-flag compare is one `CompareIR` over `Type.U64` slots), **`compiler/native_x86.py` needed no change**, and `scripts/ir_export.py` + `site/live/x86.mjs` carry a bool type reference as its own `kind:"bool"`. A bool is never a number: `print value="flag"`, arithmetic/bitwise operators, ordering, `u64(flag)`, a numeric literal where a bool belongs, `type="bool"` on `<array>` and a `bool` declaration name are each `HK202_TYPE` with a repair hint, and the existing "comparison stored in a declared `u64`" refusal now names `type="bool"` before the 0/1 recipe. `tests/test_bool_type.py` (28) drives one program through generated C (host `gcc -Werror` run), the direct Linux ELF, the browser-built HKEX on Unicorn and the IR and asserts identical bytes (`1, 11, 6, 9, 8, bool parity`), plus twelve refusals, identical C/IR messages and the published-bundle bound; `tests/test_target_parity.py` gains a `bool` row (`full` on Linux, Kernel, Ring3 and Browser) documented in `docs/TARGET_PARITY.md`. `compiler/language.py` reached the old 100,000-byte per-file published-bundle bound, so that bound is now the language's own 128 KiB source bound (`MAX_SOURCE_BYTES`, 131,072) in `scripts/build_public_browser_compiler.py` and the Worker's mirror constant, pinned equal by the same test. **BIOS QEMU, CPL3 guest and physical hardware NOT RUN for a new bool example** (the QEMU/ISO suites of both workflows ran unchanged); no bool array, bool arithmetic or bool output exists by design. |
| M2-UX28 a whole struct value on every backend (typed IR, direct x86-64, browser) | PR #288 head `0bb1860`: `Validate prototype` `49994717004` `test` job SUCCESS (15m18s, **1334 tests** in 167s including the `gcc`/TinyCC differential, the whole QEMU/ISO suite and the real CPL3 Ring3 proof), CodeQL `49994717003` (actions, c-cpp, javascript-typescript, python), Gitleaks `49994711598`, Agent standards `49994716909` and dependency review `49994716947` SUCCESS. Squash-merged as `387b097`; merged-main push runs `Validate prototype` `50003149028` `test` job SUCCESS (**1340 tests** in 158s on the merged tree), CodeQL `50003149070`, Gitleaks `50003149160`, Agent standards `50003148984` and Pages `50003149186` SUCCESS. CI evidence for the feature itself: `PASS html-struct-values-report.html: native 942 bytes, sha256 c457b71d25a3435c, stdout b'7\n7\n14\n1\nstruct values\n'` (direct Linux ELF vs GCC-generated C) and, on real CPL3 in BIOS QEMU, `native 718 B / C 166 B, identical CPL3 events ['M5_C_USER_VALUE=7', 'M5_C_USER_VALUE=7', 'M5_C_USER_VALUE=14', 'M5_C_USER_VALUE=1', 'M5_F2_USER_TEXT=struct values', 'M5_C_RING3_EXIT_OK', 'M5_C_USER_FRAMES_RECLAIMED', 'M5_RUN_DONE']`. Locally (no `gcc`, no QEMU) the direct Linux ELF and the Unicorn-run browser HKEX print the same recorded bytes for one program that returns a struct, passes it by value, copies it whole, reads and writes a nested member, holds a struct array and compares every operand shape, and the local suite's failure set was a strict subset of `origin/main` `a8682ca` in the same container | `HK213_STRUCT_VALUE` is gone: `compiler/language.py`'s retired message, `compiler/ir.py`'s four refusal sites, `compiler/diagnostics.py`'s hint and the `htmlk explain` entry were removed together, and the catalog-coverage test re-derives both directions. One whole struct value is now one block of 8-byte slots in every lowering. `compiler/ir.py`: an expression's type may be the declared `StructType` (a struct variable, one struct array element, a whole nested member such as `r.tl` via `StructType.member_span`, or a struct-returning call), `<let type="P" value=...>`/`<set>`/`<set name="pts[i]">`/`<set name="r.tl">`/`<return>` carry it, a struct parameter accepts a nested member or a call, and a struct-returning call used as a parameter or `==` operand is bound to one hidden `htmlk_value_N` local so it still runs exactly once in source order. `compiler/native_x86.py`: a struct argument passes the address of the caller's block, a struct return writes through a hidden `R11` pointer saved at entry into a frame slot, each struct call site gets a scratch block from `_make_frame`, a whole copy is one load and one store per slot (two new assembler primitives, `mov_load_base`/`mov_store_base`), a struct array row is one bounds-checked index times its field count, and `_array_element_homes` refuses to home a struct element. `scripts/ir_export.py` + `site/live/x86.mjs`: schema 2 adds the document's `structs` table, `struct:Name` expression types, struct parameters/returns/array elements, the `array_field`/`array_set_field` nodes and the same `R11` convention, with a struct place whose type disagrees with its binding, its array row or the callee's declared return failing closed (`HKX_TYPE`). `docs/TARGET_PARITY.md` gains a `struct_values` row (`full` on Linux, Kernel, Ring3 and Browser) that `tests/test_target_parity.py` re-derives by compiling one program for every target, and `tests/test_struct_value_backends.py` (15 tests) executes the direct Linux ELF and the browser HKEX on Unicorn and compares both with the recorded bytes. Seven existing test modules moved their whole-value cases from refusal to carried and now require byte-identical messages from both front halves. **NOT RUN:** the generated-C side of the differential (no `gcc` in this container; CI compiles and executes it), BIOS QEMU boot, the CPL3 guest and physical hardware. |
| Linux userland program from shared HTML-like language | LOCAL + CI PASS (PR #19) | Same parser and M2 math source compiled to a normal unprivileged x86-64 Linux executable, executes with correct stdout and exit code 0; mutation and malformed-input negative control in scripts/test_linux.py; NO Linux OS/desktop implemented |
| Linker/bootloader integration | LOCAL PASS | `boot/`, `scripts/build_boot.py`; pinned Limine 12.11.1 and protocol header, generated ELF + hybrid bootable ISO |
| QEMU kernel boot | LOCAL PASS + CI PASS (M1) | `scripts/test_boot.py` real x86_64 BIOS QEMU, original and altered HTML source both boot; debugcon output + exit code 33; negative controls pass. GitHub PR #13 Actions run `45027891902` SUCCESS and main run `45029073618` SUCCESS |
| Physical PC boot | NOT RUN | Browser emulation and QEMU do not establish physical hardware support |
| M3 physical memory-map/HHDM bootstrap (PR #38, opt-in slice) | Initial branch CI `45092535635` and integrated PR CI `45093041196` SUCCESS | Pinned Limine memory-map and HHDM requests are made only in explicit `--memory-probe` test images. `boot/page_pool.c` validates <=128 regions and only chooses usable 4KiB pages; 16 real QEMU RAM page writes/reads succeed, 17th allocation rejected. Host GCC -O0/-O3 UBSan tests, changed-source provenance and invalid map copy rejected with QEMU non-success exit 39. Default HTML kernel boot unchanged. The physical-page pool does not itself handle faults; separate opt-in IDT proof is documented below. Virtual memory mapping and physical hardware NOT RUN; see `docs/M3_MEMORY_BOOTSTRAP.md`. |
| M3 opt-in Limine native framebuffer console (PR #39) | Final PR CI `45096047162` and push CI `45096040948` SUCCESS at `9df6e93` | `boot/console_fb.c` uses the **actual Limine RGB framebuffer**, 5x7 rasterizer, 32-bit mode/pitch/channel validation, line wrapping and safe serial fallback. `<print>` bytes from HTML-derived freestanding kernel are mirrored into mapped video pixels only under `--video-console`. Real BIOS QEMU original+mutated program checks `FB_PIXELS_OK`, plus independent **QEMU monitor screendump** validated green header, dark background and source-derived text foreground pixels. Host RGB tests GCC UBSan -O0/-O3 PASS. Explicit `-march=x86-64 -mno-bmi2` fixes a reproduced GCC BMI2 `SHLX` #UD with QEMU qemu64. Standalone opt-in ISO built in CI. The public Boot Lab now has 8 demos, and real video ISO was verified in Chromium/v86 in merged PR #43 (canvas scaled to 4:3 pane, RGB glyph pixels checked), but keyboard/Unicode/physical PC NOT RUN. |
| M3 x86-64 fail-stop CPU exception IDT (merged PR #40) | Branch PR CI `45097032454` and main CI `45097174074` SUCCESS | Opt-in 256-entry IDT with actual vectors 0–31, correct x86-64 error-code handler ABI, pure 16-byte descriptor oracle at GCC UBSan -O0/-O3. Real BIOS QEMU normal and source-mutated HTML boot PASS, genuine CPU #UD(6), #PF(14, CR2), #DE(0), #GP(13) execute and emit distinct vector/RIP/error data, halt with non-success exit 45. Combined IDT + real Limine HHDM memory probe + framebuffer render PASS. **Fail-stop only**, no IRQ/TSS/IST, fault recovery or UEFI/real PC proof; see `docs/M3_EXCEPTION_IDT.md`. |
| M3 private CR3 4KiB map/unmap (merged PR #41) | Branch PR CI `45097806441` and main CI `45097936323` SUCCESS | A private PML4 copy of Limine's active root is built from five USABLE physical pages; original CR3 page tables never edited. Supervisor-only canonical virtual alias `FFFFA00000000000` read/write matches same physical page via HHDM. Unmap via clear leaf PTE and `invlpg`; restore original CR3; source-mutated HTML kernel still runs. Separate actual QEMU post-unmap CPU #PF with CR2, failure status 45, and combined existing physical pool + IDT + native framebuffer CI PASS. Native pure C11 page-table builder under UBSan -O0/-O3 rejects occupied slot, duplicate, unaligned, invalid physical frames. **Not** an allocator, generalized mapping API, VM protection, TSS/IST, physical hardware or page-fault recovery; see `docs/M3_PRIVATE_PAGING.md`. |
| M3 owned frames + restricted recoverable page fault (merged PR #44) | Branch PR CI `45102246951` and push CI `45102194039` SUCCESS; mini-PC BIOS QEMU and GCC UBSan -O0/-O3 PASS | Pure 16-frame TABLE/DATA owner registry refuses wrong-owner/double-free and supports deterministic reclaim. Under opt-in `--paging-recover-test`, genuine CPU #PF on one reserved unmapped supervisor address allocates a zeroed physical page via Limine HHDM, maps it to private CR3, and `iretq` retries the faulted instruction. Guest validates fresh zero, virtual/physical write alias, restored original CR3, full frame release/exhaustion, source mutation, and unarmed #PF fail-stop. No arbitrary address/fault recovery; see `docs/M3_FAULT_RECOVERY.md`. |
| M3 TSS/IST dedicated #DF/#PF stacks (merged PR #46) | PR CI `45104558008`, branch CI `45104553793` and merged main CI `45104753278` SUCCESS; mini-PC native QEMU/GCC also PASS | Opt-in long-mode private GDT and privileged 64-bit TSS via `lgdt/lretq/ltr`, separate 16KiB emergency IST1 for #DF and IST2 for #PF. Real QEMU test poisons test-only IST2 and CPU raises genuine #DF vector 08; handler proves current RSP is within IST1, and halts with non-success 45. Normal #PF proves IST2. Combined IDT + recoverable one-shot #PF + owner registry + memory pool + framebuffer still passes, original/changed-source HTML runs. **No IRQs, SMP, broad exception recovery, UEFI/physical PC proof**; see `docs/M3_TSS_IST.md`. |
| M3 bounded multi-page private PT maps (PR #47, opt-in) | Branch push CI `45105414876`, PR CI `45105421245` and PR security CI `45105418201` SUCCESS at `7bfa7a1`; independent mini-PC GCC UBSan -O0/-O3 and BIOS QEMU PASS | One existing private CR3 maps three additional supervisor-only 4KiB aliases in 3 consecutive cycles, with actual CPU virtual/HHDM cross-check, no duplicate physical alias or wrong-owner unmap, mandatory TLB invalidation before frame release, deterministic reclaimed frames, original alias intact. Independent real #PF on revoked *second* page CR2=`FFFFA00000002000` (QEMU fail-stop 45), original/modified source and full physical pool + TSS/IST + one-shot iretq recovery + video composition all PASS. **Bounded 16 frames, not an arbitrary VMM**; see `docs/M3_MULTIPAGE.md`. |
| M5-A embedded read-only ROMFS (opt-in) | MAIN MERGED / CI + QEMU PASS | PR #62 merged as `4512f1d`, PR CI `45121533786` and main CI `45121995144` SUCCESS, Gitleaks main `45121995124` SUCCESS. Kernel ELF `.rodata` embeds two actual generated files with canonical-path and EOF bounds, changed-source and QEMU denial tests. Not a general filesystem. See [M5-ROMFS](../M5_ROMFS.md). |
| M5-B interactive 16550 COM1 terminal + embedded ROMFS commands (opt-in) | MAIN MERGED / CI + QEMU PASS | PR #66 merged as `6dd69ca`, PR CI `45122358516`, merged main CI `45122622108` and Gitleaks `45122622015` SUCCESS. Actual native QEMU UART RX, `help/ls/cat/exit`, input bounds, no-input idle, changed-source/original HTML output. Not a user-space program loader. See [M5-B console](../M5_SERIAL_CONSOLE.md). |
| M5 bounded runtime process creation, child wait/cancel and Ring3 IPC (merged PR #274) | PR #274 head `1845804`: `Validate prototype` `49991794484` SUCCESS (`test` job 12m09s, 96 steps), CodeQL `49991794522`, Gitleaks `49991788761`, Agent standards `49991794563` and dependency review `49991794666` SUCCESS. Squash-merged as `c027e4d` at 2026-12-17T06:38:40Z. That commit's own main push `Validate prototype` `49993728486` was **cancelled** under the workflow's `cancel-in-progress` group by the next merge, while the same push's Gitleaks `49993728388`, Agent standards `49993728406`, CodeQL `49993728394` and Pages `49993728465` succeeded; the next push (`9a6b80e`, merge of #287) then ran `Validate prototype` `49994380121` SUCCESS on a main tree that already contains `c027e4d` (that push's own Gitleaks `49994380246` failed). The first full merged-main validation containing **both** #274 and #275 is `Validate prototype` `50003149028` on `387b097` (`test` job SUCCESS, 13m49s) | `boot/user_dual.c` now permits user-mode process creation after the initial dispatch: at most two resident spaces, a synchronous batch of at most eight started processes, and children chosen by ROMFS index rather than a user pointer or machine-code buffer. `boot/user_runtime_abi.h` declares the experimental numeric INT80 ABI (self 16, peer 17, spawn 18, send 19, receive 20, yield 21, wait 22, cancel 23, receive-wait 24; results in RAX, payload in RDX, wait outcome in RDX plus exit code in RSI). A child must be a valid HKEX in a free slot; a replacement gets a fresh generation handle, and retired memory, kernel stack and inbox are cleared. Each live slot owns an eight-u64 FIFO; send delivers straight to a blocked receiver, receive-wait blocks only while a runnable peer exists, a dying peer wakes a receiver with status 1, and a call that would block both tasks returns status 2. A completion record keeps the immutable ROMFS path and generation handle, can be collected once (even after the slot is reused), and wakes a waiting parent; cancel retires only the caller's own live inactive child, including a blocked one. The dual console gains `catalog`, a `cancelled=N` status field and eight-record history with actual retirement order. `scripts/test_m5_runtime_lifecycle.py` (new, seven real BIOS QEMU boots) covers full-width IPC, queue-full rejection, blocked parent/receiver wakeup, wrong-parent and stale-handle rejection, cancellation, the eight-process cap, completion order and history wrap, retained results across reuse, timeout wakeup, two-sided receive wait, peer closure, orphan/descendant execution, FIFO order and repeated queue use, asserting six reclaimed frames and exact COM1/debugcon records per retirement plus the runtime's own end-of-batch invariant. Environment limits: this slice is two trusted images on one vCPU, with no signals, fork/exec, PID namespace, shared memory or shell job control, and the ABI is not yet reachable from HTMLK source syntax. |
| M5 opt-in per-task x87/SSE and FS/GS context (merged PR #275) | PR #275 head `653247b`: `Validate prototype` `49993774021` SUCCESS (`test` job 15m28s, 96 steps), CodeQL `49993773957`, Agent standards `49993773946` and dependency review `49993773950` SUCCESS, and Gitleaks `49993783465` SUCCESS after an earlier attempt on the same head (`49993773397`) was cancelled. Squash-merged as `22f2496` at 2026-12-17T06:57:47Z. Its own main push `Validate prototype` `49996422793` was **cancelled**, as were the two following main pushes (`82eeedf` `49998808454`, `e99696f` `50001026589`), so the first full merged-main run that contains #275 is `50003149028` on `387b097`; the other workflows of `22f2496`'s push (CodeQL `49996423283`, Gitleaks `49996422821`, Agent standards `49996422771`, Pages `49996422827`) succeeded | The separate `--dual-fxstate` profile requires dual HKEX plus hardware CPUID for x87, FXSR, SSE2 and FSGSBASE, and refuses a pre-existing enabled OSXSAVE/PKRU state or AMD fast FXSAVE instead of discarding unrepresented state. `boot/user_fxstate.c` saves the kernel FX image, FS/GS selectors and bases once, enables the legacy FXSR/SSE controls and FSGSBASE, clears CR0.EM/TS and restores and reads back CR0/CR4 plus every defined FX field at the end. Each of the two slots owns a 16-byte-aligned 512-byte FXSAVE64 image: the outgoing live slot is saved before the incoming slot is restored, selectors before bases, cancelled and retired slots are cleared, and a dynamically spawned child starts pristine. The owned-frame fault path additionally accepts a genuine x87 #MF here, while the default integer profile still rejects floating-point instructions with #NM and SSE #XM remains fail-stop. `scripts/test_m5_fxstate.py` (new) checks all 16 full-width XMM registers, two x87 stack entries, both control words and FS/GS selectors/bases across repeated real switches, under nonyielding alternating timer IRQs, for a dynamically created child (pristine entry, parent restored after a blocking wait), for a cancelled child whose live state must not reach the next generation in the reused slot, and for #MF/AVX fault isolation with a healthy peer. NOT RUN: KVM/bare metal, a delivered #XM, AVX/YMM/ZMM state, SMP and physical hardware. |
| M5 dual-HKEX lifecycle hardening and the merged-PR record (merged PR #294) | PR #294 head `9dccdf8`: `Validate prototype` `50010010122` SUCCESS (the `test` job, 15m09s, **1,340 tests** in 143.889s, including the whole QEMU/ISO suite with the new boots), CodeQL `50010010054`, Gitleaks `50010010160`, Agent standards `50010010026` and dependency review `50010010052` SUCCESS. Squash-merged as `2e9f97a` at 2026-12-17T08:46:19Z, and that commit's own main push passed everything: `Validate prototype` `50013421050` SUCCESS (the `test` job, 15m28s, **1,354 tests** in 169.067s), CodeQL `50013421108`, Gitleaks `50013421083`, Agent standards `50013421048` and Pages `50013421039` SUCCESS | `scripts/test_m5_runtime_lifecycle.py` no longer assumes an interleaving: the old peer-close case had slot 0 expect `IPC_INVALID` and slot 1 `IPC_AGAIN`, so it only passed while slot 0 always reached receive-wait first (reproduced on `a3c8978` with `runpair /dual-b.hke /dual-a.hke`: the program expecting `INVALID` got `AGAIN` and both tasks retired as `M5_DUAL n fault=6`). Both programs now accept either outcome and report it as a value only that slot can print (110+slot for peer-closed, 210+slot for still-runnable), the boot runs two launch batches so both real interleavings are exercised, and the check requires the slot reported as blocking to be the slot the peer closure wakes, each slot to report only its own outcome value, and `blocked == [0, 1]` — a scratch build where every batch schedules slot 0 first fails that assertion (`blocked == [0, 0]`), so the interleaving claim is not vacuous. The main batch also asserts the runtime's own end-of-batch invariant `M5_DUAL_ALL_RECLAIMED` (both slots retired, registry empty, original CR3/RSP0/kernel stack restored) once per batch. `scripts/test_m5_fxstate.py` gains the cancel-to-slot-reuse case the dual gate was missing: a live child that already set its own XMM0, FS base and x87 entry is cancelled, a new generation is spawned into the freed slot and must still enter pristine, and the parent re-checks its own XMM15, FS base, x87 control word, MXCSR and both occupied x87 entries after the child's yield, the cancel, the respawn and the wait — every check reported as a value, not a log marker. Negative control: a scratch build that skips the FX clear on cancel retirement and on reused-slot preparation makes the next generation fault on its own entry checks (`fault=6`) and the parent fault on the wrong wait outcome. Local, real BIOS QEMU 10.0.13 and gcc 14.2.0 on the author's host: `test_m5_runtime_lifecycle.py` 7 boots PASS (12.2s), `test_m5_fxstate.py` all 7 cases PASS (10.0s), the whole M4-D1 chain including `test_m5_dual_hkex.py` and `test_m5_dual_console.py` PASS, both dual profiles' kernel C sources under `-Werror` PASS, and 79 `scripts` tests plus `check_docs.py`, `roadmap.py --check` and `agent_feature_map.py validate` OK. `docs/M5_DUAL_HKEX.md` states both gate contracts, and the same PR recorded merged #274 (`c027e4d`) and #275 (`22f2496`) in this file. Only tests and documentation changed: `boot/` and the CI step list are untouched, and the local suite's failure set was byte-identical to `origin/main` `a3c8978` in the same container (AddressSanitizer shadow reservation under `ulimit -v`, and the Node-built browser compiler case). |
| M3 bounded kernel heap over owned frames (merged PR #208, opt-in) | PR #208 CI run `49078819837` SUCCESS at `5fdca36` (GCC UBSan+ASan -O0/-O3 host oracle and the real BIOS QEMU heap gate); merged as `edcada4`. That commit's own main push run `49080133153` was cancelled twice by the next merge's push under the workflow's `cancel-in-progress` group, so the first completed main run carrying the same gate, `49080548463` at `d22675f`, is the main-branch PASS for this code | `boot/kernel_heap.c` serves 1..4016-byte, power-of-two-aligned blocks out of at most 16 owned DATA frames, with per-block magic/checksum/tail canaries, coalescing of adjacent free blocks, and release of wholly free trailing frames back to the registry. `--heap-probe` runs real HHDM allocate/write/read/free/reuse/coalesce on owned frames, rejects double free, damaged header/checksum/tail, bad pointers, size 0/oversize and alignment violations, exhausts the 16-frame registry cleanly and drains to zero owned frames before the unchanged HTML kernel prints. Host UBSan+ASan and changed-source provenance plus CLI exclusivity checks pass. **Bounded 16 x 4KiB, kernel-only, no VM mapping or ring3 reachability**; see `docs/M3_KERNEL_HEAP.md`. |
| M3 kernel heap over a bounded kernel virtual window (merged PR #214, opt-in) | PR #214 CI `49087137128` SUCCESS at `65319d9` — the `python scripts/test_m3_heap.py` step that now also covers the window, the changed-HTML provenance image, the revoked-page `#PF` image and the NX fetch-denial image, and `Python unit and static-site tests`, which ran the new GCC UBSan+ASan -O0/-O3 window oracle; CodeQL `49087137085`, Gitleaks `49087137131` and Agent standards `49087137159` SUCCESS. Merged as `7be868b`; main CI `49088270961` (same heap/QEMU step, job `150998780556`) and Pages `49088270929`, CodeQL `49088270935`, Gitleaks `49088270933`, Agent standards `49088270940` SUCCESS. Before CI, the same gate also passed locally with `--sanitizers=undefined` (the ASan shadow could not be reserved in that sandbox) | `boot/kernel_vm.c` publishes at most 16 owned DATA frames in one bounded leaf window (PML4 slot 384) inside a private copy of the active PML4, refuses frames the registry does not own as DATA, refuses a second mapping of the same frame, requires `P|RW|NX` and `US=0` on every leaf, and clears the leaf plus `invlpg` before `htmlk_kfree` returns the frame to the registry. The guest probe copies the active root, switches CR3, runs the identical heap scenario through the window (12 DATA frames, because the four table frames are claimed), compares the window against the HHDM alias, proves a reused slot follows its new frame, restores CR3 and returns every table frame (`registry.live == 0`). **One fixed window, no SMP/PCID shootdown, no huge pages, no ring3 mapping, boot-time only**; see `docs/M3_KERNEL_HEAP_VM.md`. |
| General-purpose VM allocator, APIC/IOAPIC device drivers, SMP, user-space file service and writable disk filesystem | NOT IMPLEMENTED | Bounded M3 physical-page pool plus the opt-in bounded kernel heap (row above) are not a general-purpose VM allocator or multicore system; M5-A is immutable in-kernel data, not general VFS or disk I/O |
| Project-scoped GitHub Pages deployment | DEPLOYED / LIVE PASS | Project path https://eun-si123.github.io/html-kernel-os/ has HTTP 200 and actual browser boot verified, workflow run `45029073658` SUCCESS. Existing personal `github.io` repository not modified |
| Published delivery contract check (Issue #137) | LOCAL PASS on the live site, 2026-12-13: 0 errors, 2 warnings, 14 notes across 44 assets | `scripts/verify_pages_delivery.py` checks either the assembled bundle (`--artifact-dir public`) or the served site (`--base`): entry pages, UTF-8/viewport/language declarations, project-relative URLs, media types (`.wasm` must be `application/wasm`), served bytes against the committed file, the live ISO manifest (size, SHA-256 and the kernel/user source digests), the published compiler manifest, ISO 9660 signatures, and one cache token per path. The served file names a script will fetch itself (`wasm_path`, BIOS, imported modules) are followed too. `scripts/test_verify_pages_delivery.py` proves every refusal offline with local HTTP fixtures, including wrong MIME types and a stale bundle. Live result: the served `html-kernel-live.iso` is `dc3decf9…` at 4403200 bytes exactly as the manifest attests, both published sources and every compiler file match their pins, and the two warnings are `vendor/v86.wasm` and `vendor/libv86.mjs` served without a cache token; COOP/COEP are absent because GitHub Pages cannot send headers. This is a delivery result only: no browser boot, CPU execution, mobile rendering or service-worker behaviour, and `pages.yml` is unchanged. See [research note](../RESEARCH_IMPROVEMENTS_20261213.md). |
| C++/Rust-class native performance | GOAL / EXPLORATORY MEASUREMENTS ONLY | See [PERFORMANCE.md](../PERFORMANCE.md): N5 (2026-12-12) records fixed-program build/launch medians for the direct Linux ELF against GCC -O2, G++ -O2 and Rust on one shared host, and N2.9 (2026-12-13) / N5 (2026-12-14) record same-host fixed compute-kernel medians against GCC/G++/Rust (e.g. N2.9 `array` 1.00× and `calls` 1.03× GCC, with `branch` the one repeatable loss). A 2026-12-20 whole-program audit at `160eb17` is also recorded in PERFORMANCE.md (AMD EPYC 9R14 shared guest, GCC 11.2.1 `-O2 -static`: `sort-input` 50k 1.710×, `recursion-fib` 1.889×, `primes-input` 1M 1.031×, `wordcount` 22 MiB 0.840×, `fizzbuzz` 1M 0.643×, `bytes-upper-loop` 2.605× GCC). A fresh 2026-12-21 measurement at `a7954ca` (EPYC 9R45 guest, same GCC 11.2.1 `-O2 -static`, three passes pooled) adds `quicksort-input` (1.166× GCC at 20k, 1.245× at 50k) and `bytes-ref-param`, and re-measures the Linux rows: `recursion-fib` 1.114×, `sort-input` 50k 0.929×, `primes-input` 1M 1.018×, `fizzbuzz` 1M 0.573×, `bytes-upper-loop` 1.618× GCC. These are tiny fixtures and whole-process latencies on an uncontrolled shared host: steady-state CPU throughput, kernel performance and any general language ranking remain NOT BENCHMARKED |
| N4 direct x86-64 kernel ELF object + real BIOS QEMU boot (Issue #118) | LOCAL PASS: the booted kernel is machine code emitted here, with identical traces to the C kernel | `compiler/native_x86.py --target kernel` (`build_kernel_object` / `compile_kernel_source`) writes a relocatable ELF64 `ET_REL` object — `.text` (alloc+exec), an alloc-only `.rodata` holding every literal, `.rela.text` with one `R_X86_64_PC32` relocation (addend -4) per literal reference, locals-first `.symtab` defining the global `kernel_main`, and an empty `.note.GNU-stack` — with no C compiler or assembler in the path. It speaks the C kernel's ring-0 conventions exactly: the same seven `serial_init` UART writes, `<print>` bytes out to debugcon `0xe9` and COM1 `0x3f8`, decimal `print_u64`/`print_i64`, `HTMLK_DIVIDE_BY_ZERO` (exit 0x11) and `HTMLK_ARRAY_BOUNDS` (0x12), and the QEMU test-exit status 0x10. `scripts/build_boot.py --kernel-native` links it with the unchanged `boot/` runtime into the same Limine ISO; `scripts/test_native_kernel.py` booted all **13** kernel examples, a mutated source and both fault programs in real BIOS QEMU and required **identical** debugcon text and exit status against the generated-C kernel (33 / 35 / 37), while the linked `kernel.elf`'s `.text` contains the emitted bytes. `tests/test_native_kernel.py` adds **31** host tests (ELF header/sections/symbols, relocation shape and targets, code shape, port-I/O-only, fault markers, determinism, `.rodata` attestation with the exact source digest, fail-closed refusals, `readelf`/`objdump`/`ld` read-back, CLI). `--kernel-native --video-console` is refused, not silently degraded. Smallest/largest object 1216/2528 bytes (`.text` 151/1308). **Not** a UEFI, SMP, framebuffer-native or physical-hardware result; N5 remains open. See [N4_NATIVE_BACKEND.md](../N4_NATIVE_BACKEND.md). |
| N3 direct x86-64 Ring3 HKEX backend (Issue #118) | LOCAL PASS: real CPL3 execution in BIOS QEMU, identical events to the C/HKEX backend | `compiler/native_x86.py --target user` (`build_hkex` / `compile_user_source`) lowers the same N0 typed IR to a relocation-free, position-independent one-page `HKEX` image with no C compiler, assembler or linker, speaking the kernel's `int 0x80` ABI (probe `0`, unsigned report `2`, signed `4`, text `3`, exit `1`, abort `99`). `scripts/test_native_ring3.py` built every `examples/user-programs/*.html` program twice — native machine code and the unchanged C/HKEX path (`scripts/build_html_user_image.py`) — embedded each in a real Limine BIOS ISO, ran it at CPL3 under the x2APIC user timeout, and required **identical** `M5_*` report/exit events (`2026`, `tick`×2 + `2026`, six signed/unsigned reports, array/function/while values, the u64 maximum with `<halt code="7"/>` → `M5_RUN_EXIT_CODE=7`); dynamic zero-divisor and out-of-range index each become syscall `99` → `M5_E_USER_BAD_SYSCALL` with 6-frame reclaim and a live shell; changed source changes the CPU output. `tests/test_native_ring3.py` adds **25** host tests (HKEX header byte-identical to the C1 packer, RIP-relative-only text pointers, disassembled syscall id order, fault ABI, 4 KiB code/stack refusals, 8-report and 95-byte text refusals, target refusals, CLI) and one opt-in CPL3 test. Largest native program 483 of 4064 code bytes (948 for the semantics differential). `--user-app-native-proof` grants the HTML ABI only when the native backend regenerates the exact image. **Not** a kernel object/ISO, UEFI or hardware result; the kernel object is N4 (the row above) and N5 remains open. See [N3_NATIVE_BACKEND.md](../N3_NATIVE_BACKEND.md). |
| N2 direct x86-64 backend for the Linux target (Issue #118, PR #163) | LOCAL PASS + CI PASS: real machine-code execution, no C compiler in the path | `compiler/native_x86.py` lowers the N0 typed IR to x86-64 machine code and packages a static ELF64 executable (one R+X `PT_LOAD`, `PT_NOTE` with backend id + exact source SHA-256, no relocations, no dynamic linking). `scripts/test_native_linux.py` built every Linux example twice — direct machine code and the unchanged C backend plus `gcc -O2` — and both produced identical stdout and exit status on 23 programs; `tests/test_native_backend.py` adds **27** tests: recorded-native-output parity, 29 semantic cases (wrap, `INT_MIN/-1`, overshift, signed/unsigned compare, conversions, loops, arrays, functions), zero-divisor/array-bound faults (exit 65/66 with the C path's stderr markers), byte-identical rebuilds, source mutation, `objdump` round-trip of every encoded byte, and fail-closed `kernel`/Ring3/halt-code refusals. Largest image 1752 bytes; ~1.8 ms per program. **Not** a kernel object, Limine ISO, BIOS/UEFI boot, physical-hardware or performance result — N4 (the kernel object) and N5 remain open (N3 Ring3 HKEX is the row above) and the GCC/TinyCC path is unchanged. See [N2_NATIVE_BACKEND.md](../N2_NATIVE_BACKEND.md). |

## Evidence classes

- **SOURCE:** checked-in code, docs, parser tests.
- **LOCAL BUILD:** executable command and observable compiler artifact from a named environment.
- **CI:** passing run tied to exact commit SHA and job; only covers steps actually run.
- **QEMU BOOT:** real bootable artifact, captured boot log and exit assertion in an emulator.
- **PHYSICAL BOOT:** exact hardware/firmware target, reproducible observed log, and recovery safeguards.

These are not interchangeable. CI can verify code generation without proving a kernel was executed. Use [VALIDATION.md](../VALIDATION.md) for criteria.

## Next acceptance gate

**M1 gate COMPLETE**: reproducible HTML-derived Limine ISO, real headless QEMU BIOS boot, modified-source provenance and negative tests all PASS both locally and in GitHub Actions (PR #13 run `45027891902`; current main CI run `45029073618`). **M2 core gate PASSED for the documented bounded subset**: typed variables, integer operations, safe array indexing, branches, loops, scoped functions and actionable errors have positive/negative native boot tests. Five representative constant-input learner exercises were executed and changed-source verified (PR #37, main CI `45092578504`). **M3 bounded QEMU acceptance gate PASSED (PRs #38–#41, #44, #46–#47):** native Limine memory map/HHDM, bounded owned physical pages, repeatable private multi-page 4KiB mapping/reclamation, real CPU page fault rejection and one-shot iretq recovery, plus independent TSS/IST emergency fault stacks and RGB display; changed-source and negative controls verified by PR #47 branch CI `45105414876`/`45105421245` at `7bfa7a1`. **M4 bounded single-vCPU QEMU gate PASSED** in subsequent merged work (#65/#68/#69): two genuinely timer-preempted Ring3 tasks with separate CR3/TSS.RSP0, preserved CPU context, a faulted offender reclaimed and independent survivor continuing. **M5 — minimal operating environment hardening — is NEXT**: real read-only ROMFS, COM1 shell, independent HKEX Ring3 program `run`, guarded CPU faults/invalid syscalls and actual x2APIC user-timeout are implemented in opt-in experimental modes (#62/#66/#70/#72/#77/#78/#79); M5-E3 mixed lifecycle test PR #80 is merged as `b1bac26` after GitHub QEMU CI/Gitleaks PASS, while further integration/security review remains open. This is a bounded native QEMU single-vCPU environment, **not** a general heap, arbitrary-program sandbox, multi-process OS or physical device compatibility claim. M2 extension goals still open: real human usability evaluation and fair C++/Rust benchmarks; these are not claimed as shipped. Browser boot is also independently confirmed in one Chromium environment. [LANGUAGE_DESIGN.md](../LANGUAGE_DESIGN.md) holds proposed Python-like language ergonomics; [PROJECT_RISKS.md](../PROJECT_RISKS.md) holds risks, neither counts as implementation evidence.

These bounded demonstrations do not imply a general-purpose memory manager, production scheduler, secure arbitrary third-party applications, or a full OS. Distinguish verified opt-in experimental features from their broader production counterparts. The confirmed interview Q1–Q20 goals and independently testable Linux/browser paths are in [INTERVIEW_DECISIONS.md](../INTERVIEW_DECISIONS.md) and [IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md).

## M4 cooperative kernel tasks — Phase A (local native evidence)

A separate opt-in M4 experiment adds two 8KiB ring-0 task stacks, real SysV x86-64 callee-saved CPU context switch assembly, a bounded round-robin dispatcher and a checked four-state task lifecycle. Local mini-PC `scripts/test_m4_tasks.py`: GCC -O0/-O3 UBSan state/invalid-transition probes PASS; real BIOS QEMU original-source and changed-source ISO boots PASS with strict A0/B0/A1/B1/A2/B2 output and subsequent HTML-derived kernel output; duplicate/out-of-range/terminated task QEMU negative-control PASS; unsafe CLI combination rejection PASS. The normal default kernel is unchanged. See [M4_TASKS.md](../M4_TASKS.md) for exact acceptance limits. **PR #54 merged after GitHub Actions #45113338886 SUCCESS** at main `96edc5f`; M4 milestone **OPEN** until ring-3 isolation and forbidden-access rejection work.

## M4 real legacy IRQ pacing — Phase B1 (local QEMU evidence)

Opt-in, test-limited 8254 PIT+8259 PIC real IRQ0 delivered at new IDT vector 0x20, with two cooperative task stacks each receiving three timer interrupts before yielding. Real QEMU q35 under **`-cpu qemu64,-apic` only** verifies correct A0/B0/.../B2 order and generated HTML source-mutation provenance. Masking IRQ0 prevents forward progress as a bounded negative oracle. When local APIC is present, an explicit diagnostic and QEMU exit 49 replaces a hanging guest. Host PIT-rate checks under GCC UBSan -O0/-O3 pass. This is neither APIC support nor preemptive task switching. See [M4_PIT_IRQ.md](../M4_PIT_IRQ.md). **PR #55 merged** at main `a16be2e` after GitHub Actions `45114213371` SUCCESS; M4 milestone remains OPEN.

## M4 actual x2APIC timer preemption — Phase B2 (mini-PC native evidence)

New opt-in code `boot/preempt_x2apic.c` and `boot/preempt_switch.S` enables x2APIC local periodic timer (IDT vector 0x40) on QEMU q35 `-cpu qemu64,+x2apic -smp 1`, saves 15 GPRs and entire CPU interrupt frames, performs real IRQ-driven stack switches between two **non-yielding** ring-0 task loops, and safely masks the timer/restores main kernel stack. `scripts/test_m4_preempt.py` on mini-PC verifies three repeated native QEMU boots in strict A0/B0/A1/B1/A2/B2 order and subsequent HTML-derived output, changed-source/provenance, unsupported CPUs exit 51, intentionally misaligned stack pointer rejected, masked timer makes no progress beyond A0 (bounded timeout), and invalid builder flags fail closed. Independent `tests/test_m4_preempt_frame.py` GCC UBSan `-O0/-O3` checks exact interrupt frame offsets. **PR #57 merged** at main `95fce02` after GitHub Actions `45116061774` SUCCESS. This is not calibrated 100Hz, not SMP/FPU/FS-GS/CR3/ring-3 protection; **M4 milestone remains OPEN**. [M4-B2 exact contract](../M4_X2APIC_PREEMPT.md).

## M4-C1 native CPL3 + INT 0x80 syscalls and user page permissions (local evidence)

Opt-in QEMU kernel now uses verified M3 Limine memmap/HHDM and frame-owner allocator to build a **private page root** with user-code RO and user-stack RW mappings (all kernel root entries made supervisor-only). Extended opt-in GDT provides Ring 3 selectors, while TSS.RSP0 uses an independent 16KiB kernel stack (preserving IST1/#DF and IST2/#PF). Real QEMU original/changed-source runs `iretq` into CPL3, performs a private user-stack store/read, issues INT0x80 syscall 0, resumes CPL3, issues syscall 1, returns via saved CR3/main stack, releases six owned frames and runs original HTML kernel output (QEMU exit 33). Negative actual CPU tests: unknown syscall rejected exit53; user port I/O raises genuine #GP (exit45); user kernel-memory read raises #PF error 0x5 at exact CR2 and IST2, user write to RO code raises #PF error 0x7 at exact CR2 and IST2 (exit45 each). `scripts/test_m4_user.py` and GCC UBSan `-O0/-O3` host PTE tests PASS on mini-PC. **PR #59 merged and independently tested; full M4 production maturity still OPEN**: this older C1 opt-in mode has a single trusted Ring3 program and fail-stop on its faults. Later M4-C2/D tests separately demonstrate fault survival and timer-driven multi-task preemption; they do not retroactively change C1 behavior. [M4-C1 contract](../M4_RING3_C1.md).

## M4-C2 actual two-CR3 user fault containment (local QEMU BIOS)

New opt-in --exception-idt --tss-ist --user-isolation-probe allocates two distinct six-page CPL3 task images (12 of the 16 available owned frames). Program A performs a real CPL3 stack write and syscall, then triggers #PF error 0x5 (unauthorized kernel read, IST2), #PF error 0x7 (RO-code write, IST2), or #GP error 0 (privileged OUTB). The guarded exception handler checks exact active CR3, Ring3 selectors, RIP/RSP, error and CR2, restores kernel CR3 and main stack, reclaims only A frames; B runs from a separate CR3 at the same virtual address with independent physical stack, syscalls and exits, then all B frames are freed. Original HTML code executes with QEMU success 33. Three repeated native QEMU boots, three CPU fault variants, altered-source ISO proof, forged CPL0 rejection (failure exit 55) and an unexpected real survivor #GP fail-stop (45) pass locally. Host policy UBSan -O0/-O3 rejection tests also pass. **At the time of C2, M4-D was still open; the later merged M4-D1/D2 implementation now meets the bounded single-vCPU Ring3 gate.** C2 by itself remains a bounded sequential experiment with no timer-preemptive CPL3 integration. [Exact M4-C2 proof](../M4_FAULT_ISOLATION.md).

## M5-A opt-in bounded ROMFS (independent preparatory slice)

The new `--romfs-probe` build embeds a trusted, sorted, bounded file manifest in native ELF `.rodata` from actual files under `examples/romfs/`. The freestanding read-only API validates canonical paths, duplicate/out-of-order entries, file/count/aggregate byte limits, and checks read offsets/EOF without overflow. Local host GCC UBSan `-O0/-O3` tests and **genuine x86-64 BIOS QEMU** original ISO, changed ROMFS bytes in a freshly built ISO, changed HTML source in a different ISO and a negative path-denial QEMU exit 57 all PASS. `scripts/test_m5_romfs.py`, `tests/test_romfs_generator.py`, `tests/native/test_romfs.c` and [M5-ROMFS contract](../M5_ROMFS.md) capture local commands and limits. **PR #62 CI `45121533786` and merged-main CI `45121995144` SUCCESS**; A separate bounded M4-D ring3 timer/fault-survivor proof has now passed CI; this M5-A standalone ROMFS test still does not constitute an integrated user program loader or the M5 acceptance gate. No disk driver or physical device was tested.

## M5-B actual COM1 serial console and commands (independent preparatory slice)

Opt-in `--romfs-console` initializes **real QEMU emulated x86-64 COM1** and receives actual host-injected UART bytes after guest boot readiness. Freestanding input parser enforces bounded ASCII, backspace, overflow and unknown-command rejection; trusted kernel command handlers `help`, `ls`, `cat /path`, `exit` use the actual M5-A immutable ROMFS. `scripts/test_m5_console.py` passes **native BIOS QEMU input, file reads, invalid and overlong commands, recovery, idle/no-input denial, changed ROMFS bytes, changed HTML source and unsafe builder mode rejection**. Host GCC UBSan `-O0/-O3` parser state tests pass via `tests/test_serial_command.py` and `tests/native/test_serial_command.c`. **PR #66 CI `45122358516`, merged-main CI `45122622108` and Gitleaks `45122622015` SUCCESS.** This is not user-mode executable loading, M4-D concurrent CPL3 isolation, a keyboard/display driver, or a completed M5 gate. [Exact M5-B contract](../M5_SERIAL_CONSOLE.md).

## M4-D2 additional real CPU #GP/#PF offender variants (PR #68)

The merged M4-D implementation (PR #65), fault variants (PR #68) and hardening (PR #69, exact-head CI 45125073080 SUCCESS, commit `6515bbd`) can retire only the expected offender and resume a saved Ring3 survivor on distinct CR3/TSS.RSP0. Actual CPL3 port-I/O #GP(error 0) and RO-code #PF(error 7 on IST2) are tested independently after preemption, alongside the original #PF(error 5), unexpected survivor fail-stop and register/IRET safety checks. The QEMU-only limitations remain; see [D2 proof and hardening](../M4_RING3_PREEMPT.md).

## M5-C1 opt-in ROMFS-backed standalone user program (QEMU experiment)

`--exception-idt --tss-ist --user-loader-probe` assembles separate relocation-free x86-64 user code into a checked HKEX image embedded in the M5-A ROMFS. The guest validates the actual bytes, copies them into its isolated CPL3 read-only code page and writable user stack, and reuses the existing M4-C1 syscall/return path; it reclaims six owned frames on successful exit. Real BIOS QEMU checks 2026→2027 program mutation, changed HTML output, invalid image rejection, unexpected syscall denial and genuine forbidden CPL3 port-I/O #GP. Host UBSan O0/O3 and source tests PASS, final PR #70 head `981dc43` CI `45126708750` and Gitleaks `45126705465` passed, and PR #70 **merged into main** as `4d3d735`; see [M5-C1 contract](../M5_USER_LOADER.md). This is not an ELF loader, a compiler for HTML user programs, a general syscall ABI, a console `run` command, or M5 acceptance.

## M5-D1 opt-in interactive COM1 -> ROMFS -> real CPL3 user program (local QEMU)

`--exception-idt --tss-ist --romfs-run-console` combines the proven M5-B actual UART input and M5-C1 separate loaded HKEX program **without changing either standalone boot mode**. Actual BIOS QEMU accepts `help/ls/cat/run /apps/hello.hke/exit`, enters Ring3 and returns to the native shell twice with independently reclaimed six-frame contexts. Missing/invalid/traversal programs are rejected before user entry while shell remains interactive; independent modified HTML and modified app assembly change real ISO and guest output. Corrupt HKEX integrity is rejected without shell loss; idle no-input and impossible build-flag combinations are negative controls. Native COM1 TX user output is independently checked. **PR #72 merged to main** as `4bcc4ca`, exact PR native CI `45127468347` and `45127462226` SUCCESS; Gitleaks PR `45127465708` SUCCESS. Main-branch CI runs are checked separately. Not full generic M5/real PC support. See [M5-D1 contract](../M5_INTERACTIVE_RUN.md).

## M5-E1 guarded actual CPL3 faults returned to native UART prompt (local branch)

`--exception-idt --tss-ist --romfs-run-console --user-fault-recover` reuses the merged M5-D1 true COM1/ROMFS/HKEX CPL3 process but additionally rejects forged privilege/CR3/IRET frames and safely abandons a known active user task after real CPU #GP(0), #PF(5/7 on IST2), or #UD, returning to the still-running UART shell after six owned frames have been released under the trusted original kernel CR3/main stack. In three repeat QEMU boots, all four faults are followed by a fresh successful `run /apps/hello.hke`; changed source/user assembly -> different native ISO/real output, invalid command flags and unknown-syscall fail-stop are independently tested. Host GCC UBSan `-O0/-O3` policy guards PASS. **M5-E1 PR #77 merged `923f353` after GitHub CI/Gitleaks PASS; physical hardware NOT RUN.** No timer preemption/timeout on malicious infinite loops or production syscall isolation. [M5-E1 contract](../M5_USER_FAULT_RECOVERY.md), [Issue #75](https://github.com/Eun-si123/html-kernel-os/issues/75).

## M5-E3-A integrated process failure lifecycle regression (branch-only test extension)

The M5-E2 real QEMU regression now additionally runs a **single-guest integrated failure sequence** with genuine x2APIC retirement, user #GP/#PF5/#PF7/#UD faults, invalid syscall ID/argument retirement (PR #78), *two* independent valid program reruns and corrupt/missing/traversal HKEX rejection before timer activation. Two generated test ISOs verify exact task-start and timer-start counts and all six-page reclamation outcomes independently, using true COM1 input and final HTML-generated guest execution. This E3-A regression passed exact-head PR #81 CI (`45133520447`, `45133526808`) and Gitleaks (`45133523871`), and **merged** as `06112fd`. M5-E3 overall production lifecycle/security acceptance remains OPEN. [M5-E2 and E3-A native evidence](../M5_USER_TIMEOUT.md), [Issue #75](https://github.com/Eun-si123/html-kernel-os/issues/75).

## Site and licensing

The `site/` directory contains source code for a separate project website. Avoid changing another `github.io` repository or enabling Pages without explicit authorization. No repository license has yet been selected, so public visibility alone does not grant open-source reuse rights.

## Boot Lab live trace rollout

The Boot Lab source now includes raw-on-arrival COM1 rendering, real BIOS text-cell VGA event logging, optional v86 CPU run/stop observation mode, explicit manual CPU pause and a read-only view of the exact HTML example used to build each ISO. **Live Chromium/v86 verified after merge PR #48** at main commit `ce833cc9`: Pages Actions `45110667679`, full native CI `45110667686` and Gitleaks `45110667703` SUCCESS. At 390px viewport in slow CPU observation mode, real SeaBIOS and `Booting from DVD/CD...` VGA lines appeared at 1.99s, first COM1 at 5.55s, exact `VIDEO PASS` at 5.56s; the real framebuffer glyph pixel was `(224,240,228)` and canvas matched its 337px-wide panel. `source-active` highlighted the matching `<print>VIDEO PASS</print>` HTML source line, manual real VM pause/resume succeeded, and verified COM1 replay completed. A separate normal-speed real basic ISO boot at 1.05s matched the source HTML literal with BIOS VGA preceding COM1. Browser console: 0 errors. This is one Chromium browser environment, NOT UEFI or physical hardware validation. The ISO contains a native ELF kernel and pinned Limine boot components, not HTML source files. See [BOOT_LAB_LIVE_TRACE.md](../BOOT_LAB_LIVE_TRACE.md).

## M4-D1/D2 real CPL3 x2APIC preemption and live fault-survivor integration (2026-11-23 local QEMU)

The opt-in mode requires exception IDT, TSS/IST and user preemption. On a single QEMU q35 CPU with x2APIC, two distinct-CR3 CPL3 **never-yielding** tasks are switched by genuine periodic hardware IRQs. Each task has a separate privileged TSS.RSP0 interrupt stack, distinct code/user-stack physical pages, validated 160-byte GPR/IRET frames, user CPU checks of all 15 GPR sentinels, and physical stack progress counters. In D1, three repeated native QEMU boots show A0 B0 A1 B1 A2 B2, restore original CR3/stack, reclaim all 12 owned frames and run HTML-generated output (exit 33). Negative controls prove masked timer cannot schedule, unsupported x2APIC CPUs fail 57, wrong CS fails 57, and source mutation builds a different ISO with real changed guest output. Host frame-policy GCC UBSan -O0/-O3 passes.

D2 combines true user preemption with **genuine CPL3 #PF** error 5 on dedicated IST2 after both tasks have made progress. A's live CR3, selectors, RIP/RSP, exact CR2 and owner state are checked before retiring A; A's six pages are freed only after switching to **B's already saved** CR3 and TSS.RSP0. B continues with the preserved CPU context, finishes five observed timer steps, then releases its six pages (exit 33). Three repeated real QEMU boots and altered-source ISO verified; unexpected B #GP still fail-stops with exit 45 rather than reusing A's recovery. See [M4-D1/D2 evidence](../M4_RING3_PREEMPT.md). **Latest combined exact-head CI verified:** PR #69 Actions run 45125073080 SUCCESS, merged commit 6515bbd; prior D1/D2 implementation PR #65 and GP/RO extension PR #68 were also merged. A general untrusted process loader, validated syscall pointers, FS/GS/FPU state, SMP, UEFI and physical machines remain NOT RUN. M4 product maturity remains OPEN.

**M4-D independent hardening (PR #69 merged, exact-head CI verified):** Existing D1/D2 tests still pass after both fixed test payloads validate all 15 GPR values on every nonyielding Ring3 loop, rather than checking RBX/R12 alone. A forged R15 now produces true CPU #UD vector 6 inside the offending user's mapped code; this repairs a confirmed out-of-image common fault-label branch that previously produced unrelated #PF vector 14. Wrong active CR3 during an actual IRQ fails closed exit 57, and revoking B's already executed code PTE forces a real post-CR3-reload instruction #PF with error 0x14 and RIP=CR2, proving stale translation cannot keep B running. The host Ring3 frame guard additionally rejects IOPL3, NT, VM flags (GCC UBSan -O0/-O3 PASS). [M4-D hardening negatives](../M4_RING3_PREEMPT.md).

## M5-E1 follow-on: invalid syscall is a per-program failure (feature branch)

On top of #77 guarded CPU-fault recovery, a separate branch now handles an invalid `INT 0x80` ID or argument **only** in opt-in `--user-fault-recover` mode. The guarded CPL3 syscall dispatcher aborts the active HKEX process through the existing original-CR3/kernel-stack recovery, reclaims all six physical frames and reports `M5_ERR_USER_SYSCALL` to the still-live COM1 prompt. The existing M4-C1 and standalone M5-C1 fail-stop rules remain unchanged. Local actual native QEMU executes good → bad ID → good and good → bad argument → good with shell `help` and `exit`, in addition to the existing 3× four-exception fault-survivor suite. **PR #78 exact-head GitHub CI/Gitleaks PASS and merged `881ea55`;** no timer bound, arbitrary user pointer ABI or physical hardware. See [M5-E1 contract](../M5_USER_FAULT_RECOVERY.md).

## M5-E2 actual x2APIC timer budget for a nonyielding loaded user executable (merged PR #79)

The optional `--romfs-run-console --user-fault-recover --user-timeout` mode integrates existing M5-C1/D1/E1 ROMFS/COM1/Ring3 process handling with the **real M4-D 15-GPR x2APIC interrupt assembly**. A separate `spin.hke` user image never yields; after four actual CPU timer IRQ entries on TSS.RSP0 the kernel restores the original supervisor CR3 and shell stack, masks the timer, reclaims all six owned process frames, and continues handling UART `run` commands. Three repeated real BIOS QEMU boots each exercise two forced nonyielding terminations, successful ordinary user execution, and genuine CPU exception recovery; changed HTML/app sources alter native ISOs and observed CPL3 output. Host GCC UBSan O0/O3 rejects forged timer frames. Unsupported x2APIC CPUs fail closed and masked real timer proves **no fake progress** (the nonyielding guest keeps spinning until a host-killed timeout). Local QEMU PASS; **PR #79 exact-head QEMU CI and Gitleaks PASS, merged `220e657`; physical hardware and broad untrusted process safety NOT RUN/not claimed**. This is a bounded interrupt-count, not a calibrated wall-clock timeout. See [M5-E2 exact evidence](../M5_USER_TIMEOUT.md) and [Issue #75](https://github.com/Eun-si123/html-kernel-os/issues/75).

## M5-E3 mixed user lifecycle stress (merged PR #80)

New `scripts/test_m5_process_lifecycle_stress.py` **interleaves all current M5-C1/D1/E1/E2 runtime outcomes in the same guest boot** using actual Ring3 HKEX programs, x2APIC hardware timer and real COM1 input. Three repeat QEMU q35 x86-64 boots, each with 7 successful process exits, 2 nonyielding-app IRQ timeouts, 4 genuine CPU faults, 2 invalid-syscall program aborts, plus help/cat/not-found and final HTML-derived native output, PASS locally; distinct six-frame reclaim markers are checked for every outcome. Uses the merged M5-E2 runtime unchanged; adds CI test step and [exact stress contract](../M5_PROCESS_LIFECYCLE_STRESS.md). **PR #80 Actions `45132097651`/`45132103780` and Gitleaks `45132103800` SUCCESS; exact-head QEMU CI/Gitleaks PASS and merged `b1bac26`; physical hardware and general untrusted-program security remain unverified and cannot be inferred.** M5-E3 further hardening and M6 are still OPEN.

## M5-E3-B guarded user DIV0 / debug / INT3 traps (local native QEMU)

**Confirmed before fix:** an actual native `divq` with zero divisor in a valid Ring3 HKEX program triggered CPU #DE vector 0 and killed the **entire** live UART kernel (QEMU exit 45, `M3_EXCEPTION V=00`). The opt-in M5-E1 exception gate now additionally recovers #DE, ICEBP/#DB and INT3/#BP only from an active guarded CPL3 task with matching private CR3, original supervisor return stack, owned six-frame registry and strictly bounded RIP/RSP. Unlike faults, trap-class #DB/#BP may point at exactly the one-byte-after-end address. Since x86 checks INT3 gate DPL, only this opt-in recovery mode changes IDT #BP gate to DPL3; default/older modes keep DPL0 and fail-stop. Actual QEMU BIOS in `scripts/test_m5_user_trap_containment.py`: **2 non-timer and 2 live-x2APIC whole boots each execute 6 real traps followed by 6 healthy re-runs**, plus exact one-byte INT1/INT3 boundary cases, and each releases all six owned frames; separate legacy guest builds prove #DE/#DB/#BP still fatal without opt-in recovery. The new M5-F1 HTML user compiler was also integrated in one real x2APIC guest boot with recovered #DE/#BP, a timed-out infinite loop and three successful HTML-compiled user program runs. Host frame validation GCC UBSan -O0/-O3 PASS. **Local acceptance PASS only; PR #84 exact-head CI/merge, physical hardware and untrusted-code security NOT YET VERIFIED**. See [fault recovery contract](../M5_USER_FAULT_RECOVERY.md) and [Issue #75](https://github.com/Eun-si123/html-kernel-os/issues/75).

## M5-F1 — shared HTML language emits an independent user executable (merged PR #83)

A new `--target user` backend of the **same** `compiler/language.py` typed AST and C generator emits bounded numeric `INT 0x80` reports, not privileged kernel OUTB instructions. The opt-in `--user-app-html examples/user-programs/html-hello.html` flag compiles the HTML into a relocation-free <=4KiB HKEX image, embeds it in immutable ROMFS, then uses existing M5-E2 COM1/run/Ring3/private-CR3/task-exit logic. **Real BIOS QEMU x86-64**: 3 complete boots each invoke HTML-derived `/apps/hello.hke` twice, reclaim six owned frames after every run, also interrupt a distinct non-yielding user app with actual x2APIC and exit through original HTML kernel output. Mutating *only* user HTML arithmetic `1046→1045` produces different ISO and actual Ring3 `M5_C_USER_VALUE=2027` versus `2026`; mutating only kernel HTML also changes native guest output. Host tests reject unsupported user strings/signed or repeated output shapes, malformed/oversized/symlinked sources and invalid builder modes. **PR #83 exact-head QEMU CI runs `45135485279`/`45135491950` plus Gitleaks `45135491869` PASS and merged into main at `b38adf0`**; physical hardware NOT RUN. This is trusted build-time code, single numeric syscall result, no arbitrary program loading or text pointer API. [M5-F1 full acceptance and limitations](../M5_HTML_USER_PROGRAM.md).
## M5-E3-C: malformed Ring3 syscall frame is a per-app failure (local QEMU)

**Pre-fix genuine guest proof:** one `INT 0x80` after an ordinary CPL3 register write of an invalid user RSP caused `M4_BAD_RING3_SYSCALL_FRAME`, QEMU exit 53, and the COM1 shell died *even with recovery enabled*. The new `boot/user_syscall_policy.c` independently verifies actual 160-byte TSS.RSP0 saved syscall-frame position, CPL3 CS/SS and flags, active private CR3, original saved supervisor CR3/stack, selected task, six owned frames and uncompleted state **without reading the offending user RIP/RSP**. Only a verified active user is retired and its frames released; malformed kernel or stale ownership remains fatal. Local [native CPU proof](../M5_USER_SYSCALL_FRAME.md): two real QEMU boots without timer and two with actual x2APIC; **5 invalid userspace RSP/RIP cases + 5 successful HTML-compiled HKEX reruns per boot**, COM1 and `exit` PASS; a legacy M5-D1 guest still fail-stops (53). Native host GCC UBSan O0/O3 policy negatives PASS. Another real QEMU boot interleaves the merged M5-F2 HTML text app 3 times, a malformed saved user RSP, an invalid text pointer and x2APIC timeout with separate cleanups (all PASS locally). **PR #87 exact-head CI and merge remain pending;** malicious bad RSP during *timer IRQ*, general unsafe user code and physical hardware still OPEN.

## M5-F2 — bounded real Ring3 ASCII text syscall and validated copyin (merged PR #85)

Building `examples/user-programs/html-message.html` with `--user-app-html` now creates a separate native HKEX with a checked `INT 0x80` ID 3, `RDI` actual private RO-code pointer, and `RSI` 1..96 bytes. Guest kernel requires valid CPL3/CR3/active user frame and no prior report; a pure subtract-first guard ensures all bytes stay inside the loaded user executable code page. The payload must be printable ASCII plus one final newline; every byte is validated before any COM1 output. **Native QEMU** 3 BIOS boots run the HTML string app twice, reject actual CPL3 calls with forged supervisor pointer, overflowing length and in-range escape/control bytes into task-only error (no terminal escape), reclaim all six pages after each app, execute another nonyielding app through true x2APIC timeout, then run original HTML kernel output. Mutating *only* text HTML changes HKEX/ISO/actual UART; mutating kernel HTML separately changes the final real guest output. Host GCC UBSan O0/O3 pointer bounds guards PASS. A real source-level absolute `R_X86_64_32` bug was detected in QEMU and prevented with `-fpie` plus prelink relocation-type checks rather than weakening safety validation. **PR #85 exact-head GitHub CI and Gitleaks PASS, merged `92d1132`; physical hardware NOT RUN.** This is one trusted build-time ASCII result, not generic user copyin, multiline output, real PC or arbitrary untrusted app support. [M5-F2 contract](../M5_HTML_USER_TEXT.md).

## M5-E3-C mixed lifecycle and two-byte breakpoint boundary follow-on (local test branch)

On top of the separately reviewed M5-E3-B #DE/#DB/#BP recovery code (PR #84) and the M5-F1 HTML user program compiler (merged PR #83), the proposed E3-C testing slice extends **existing** CI-run native scripts without modifying the kernel or its configuration. The actual QEMU `test_m5_user_trap_containment.py` now validates **two-byte `INT $3` at the final instruction** in addition to one-byte `INT3` and `ICEBP`, over two E1/no-timer and two E2/real-x2APIC boots with seven offending programs and seven valid re-runs each; M5-C1 legacy fail-stop behavior remains checked. The separate `test_m5_user_fault_recovery.py` now runs seven distinct CPU fault types followed by a normal program and six-frame reclaim each, in three boots. The original PR #80 mixed `test_m5_process_lifecycle_stress.py` now interleaves seven CPU faults (#GP, #PF5/7, #UD, #DE, #DB, #BP), **two actual nonyielding x2APIC timeouts, seven normal user programs, two invalid syscalls**, ROMFS command errors and clean HTML-derived exit in each of three QEMU boots. Host 180 Python + 33 script tests PASS. **PR #86 QEMU CI and Gitleaks PASS and merged `bed35aa`; physical-machine boot and general untrusted-program isolation are NOT claimed.** See [mixed lifecycle contract](../M5_PROCESS_LIFECYCLE_STRESS.md) and [Issue #75](https://github.com/Eun-si123/html-kernel-os/issues/75).

## M5-F3 — bounded repeated HTML user reports (2026-11-23 feature branch)

Extend M5-F1/F2's single-output restriction only for opt-in `--user-app-html` code: `<repeat>/<while>/<if>` may contain bounded string or unsigned-number `<print>` statements with **one mandatory unconditional final top-level print**; static worst-case user report count is at most eight. Independently the kernel counts each successful Ring3 `INT 0x80` ID2/ID3 report and retires a program on its **ninth** syscall while preserving the COM1 shell and reclaiming all six owned frames. Actual mini-PC BIOS QEMU 3-boot proof: two HTML apps per boot print four `tick` lines + two 2026 results, a distinct hand-assembled program delivers exactly eight `777` reports then receives `M5_ERR_USER_SYSCALL` on the ninth, a non-yielding Ring3 task is terminated through real x2APIC, and original source-derived kernel output follows. Independently changed user HTML affects genuine UART text/numeric bytes and ISO, independently changed kernel HTML affects native final kernel output; a 9-report HTML source is rejected before ISO creation. **PR #88 exact-head QEMU CI/Gitleaks PASS and merged `9a01fac`; physical PC NOT RUN**. Existing older standalone modes retain their previous single-report behavior. This is not dynamic arbitrary text/printf, generic pointer syscall handling, SMP, or broad program safety. [M5-F3 contract](../M5_HTML_MULTI_REPORT.md).

## M5-E3 last-instruction `INT80` boundary — strict valid exit versus per-task denial (PR #89)

**Verified pre-fix:** a separately assembled known HKEX CPL3 app ending with the actual `INT 0x80` instruction saves CPU RIP precisely at executable code end, which the previous `>= end` guard interpreted as a fatal invalid user frame, QEMU exit 53 and whole COM1 shell loss. The proposed opt-in handler accepts this **one-past-end RIP only as a terminal syscall boundary candidate** after strict Ring3 CS/SS, live owner/CR3 and user stack proof; a correctly completed syscall ID1 returns to the trusted kernel stack without IRET, while a nonterminating report or unknown ID at code end retires only the offending task and lets the next UART command execute. Other RIP-outside-code, legacy M5-C1 and false ownership still fail-stop. Actual QEMU [proof](../M5_USER_SYSCALL_EOF.md) includes valid/invalid EOF image variants under real x2APIC, a separate HTML-string user task and no-recovery negative guests, with modified source/output provenance. This complements merged PR #87's corrupted saved user stack owner guard; **PR #89 exact-head QEMU CI/Gitleaks PASS and merged `9bcf037`; physical hardware NOT RUN**.

**EOF + malformed-frame integration:** after combining the two independent guarded M5 user syscall repairs, the original five-case bad-stack/RIP native test asserts **four malformed-stack owner-verified retirements plus one dedicated EOF nonterminating-syscall retirement**, with all five total user frames reclaimed and five healthy HTML Ring3 reruns. This avoids an incorrect one-size-fits-all error marker and retains both security-relevant policies. Local real QEMU acceptance PASS; exact combined PR-head CI/merge independently required.
## M5-E3-D native x2APIC IRQ corrupted user stack recovery (local QEMU)

**Verified pre-fix crash:** a real Ring3 HKEX executable wrote `RSP=0` then looped with no syscall. A true x2APIC timer IRQ saved RSP0 user value 0 and the strict timer policy rejected it with `M5_E2_UNTRUSTED_RING3_IRQ_CONTEXT`, QEMU exit 57, killing the live COM1 shell. The opt-in M5-E3-D fallback preserves the normal strict IRQ policy and handles invalid *user* RIP/RSP **only** if the independently host-tested exact TSS.RSP0 160-byte CPU frame, CPL3 selectors/IF/IOPL, current private CR3, six owned frames, original supervisor CR3/stack, and live-task status all match. Real IRQ EOI then safely retires that task, reclaims its frames and serves COM1 commands without trusting either corrupt user register. **Three full native QEMU BIOS boots, each with 4 malformed-stack nonyielding tasks and 5 healthy HTML-compiled text app reruns, plus one ordinary four-tick timeout, PASS locally**. Pure GCC UBSan O0/O3 owner guard and original masked-timer, unsupported-x2APIC negatives PASS. PR #90 exact-head GitHub QEMU CI/Gitleaks PASS and merged `16d4291`; physical hardware NOT RUN, and different exception vectors with corrupted user RSP remain OPEN. See [M5-E3-D contract](../M5_USER_BAD_IRQ.md).

## M5-F4 bounded user exit status for actual HTML-generated CPL3 apps (merged PR #92)

The shared compiler now supports an opt-in **user target only** final `<halt code="0..255"/>`: a verified compile-time literal becomes the ID 1 `INT 0x80` argument, and the live COM1 shell receives `M5_RUN_EXIT_CODE=N` for a nonzero status only after its current loaded Ring3 task has completed and all six owned frames have been reclaimed. Existing zero-code `M5_RUN_DONE` and legacy kernel/Linux/M4/M5-C1 semantics are preserved. An out-of-range source value is rejected before an ISO; a handcrafted syscall exit 256 causes **only its owner task** to be reclaimed with `M5_ERR_USER_SYSCALL`. Three complete local QEMU BIOS boots interleave code7, valid last-instruction exit7, invalid exit256, real CPU #UD, genuine x2APIC nonyielding-task timeout, healthy reruns and normal HTML-derived kernel completion; independent code0 and code255 ISOs and host invalid-input/unit checks PASS. **PR #92 exact-head native QEMU CI/Gitleaks PASS and merged `162aa4c`; physical PC NOT RUN.** This is neither a POSIX user process ABI nor a safe arbitrary binary loader. [M5-F4 exact contract](../M5_HTML_EXIT_STATUS.md).

## M5-F5 full unsigned 64-bit Ring3 user reports (merged PR #93)

A verified mismatch between the shared M2 HTML `u64` type and the native user syscall ABI meant a valid HTML app reporting an unsigned value above 9999 was killed as invalid (the kernel formatter was limited to 32-bit values and a 5-byte stack buffer). M5-F5 introduces a 20-byte bounded decimal formatter with exact unsigned 64-bit input and lets **only `--user-app-html` opt-in builds** report the full 0..UINT64_MAX range via the existing CPU `INT 0x80` ID 2. Per-process eight-report budget, private CR3/stack, six-frame cleanup, and validated printable user text remain unchanged; standalone M5-C1 still rejects >9999. Three complete local QEMU BIOS boots each run true `2^32`/`UINT64_MAX` HTML reports, a handcrafted valid 10000 report, a crafted ninth report rejected as protocol error, genuine x2APIC timeout, healthy rerun and correct HTML-derived exit. Additional QEMU proves source-mutation changes ISO/actual UART output, eight full UINT64_MAX prints work, and compiler overflow is rejected without ISO. **PR #93 exact-head GitHub QEMU Actions `45144365569`/`45144419904` and Gitleaks `45144420245` PASS; merged `b88c182`; physical PC NOT RUN.** [Exact M5-F5 proof](../M5_HTML_U64_OUTPUT.md).

## M5-E3-E genuine Ring3 #UD with poisoned user stack (merged PR #94)

A confirmed gap remained after merged #90: a known valid CPL3 program changing RSP to zero and executing `UD2` before the next timer IRQ **kills the whole kernel** (pre-fix actual BIOS QEMU `M3_EXCEPTION V=06`, exit 45), despite the separate IRQ recovery. An independent exact five-qword CPU #UD exception-frame/TSS.RSP0, Ring3 CS/SS/RFLAGS, owner CR3, six-live-frame, original kernel stack, code RIP and poisoned-user-RSP policy now allows **only** this proven active user #UD task to be retired through the existing safe supervisor CR3/RSP handoff, with owner frames reclaimed and real UART shell preserved. The ordinary strict exception policy is unchanged. Three complete QEMU x2APIC boots each execute 4 independently assembled bad-RSP UD2 apps + 5 healthy HTML text user reruns + normal real timer expiry; E1 without timer and older M5-C1 actual fail-stop controls also pass. Host GCC UBSan `-O0/-O3` rejects forged CPL0/TSS/CR3/flags/owner/stack contexts. **PR #94 exact-head QEMU Actions `45145677104`/`45145738649` and Gitleaks `45145738754` PASS, merged `b4628d7`; physical PC NOT RUN.** No recovery is claimed for #GP/#PF/#DB etc with a poisoned stack. See [M5-E3-E proof](../M5_USER_BAD_UD.md).

## M5-E3-F true CPU divide-by-zero with poisoned Ring3 RSP (merged PR #95)

Another confirmed kernel-liveness gap after E3-E: a user program that sets `RSP=0` and then executes an actual zero-divisor `DIVQ` still caused kernel-fatal **#DE vector 0**, QEMU exit 45, before any x2APIC IRQ. Since both #DE and #UD use an exact **40-byte five-qword fault-class CPU frame**, the existing E3-E verified owner guard has been generalized to **only** vectors 0 and 6, while all different vectors retain their earlier strict policy, including different error-code and trap stack layouts. A verified current private CR3/TSS.RSP0, code RIP, privileged saved CS/SS, expected IF/RFLAGS, six-live-frame owner, saved kernel stack and genuinely poisoned user RSP are required before the normal trusted supervisor CR3/RSP handoff and task cleanup. Three complete real BIOS QEMU boots each recover four independent bad-RSP DIVQ programs and successfully reexecute five HTML user programs, with a normal real timer expiry; no-timer recovery, legacy M5-C1 fail-stop and previous E3-E #UD regression also PASS. Host GCC UBSan O0/O3 rejects all other vectors and forged ownership. **PR #95 exact-head CI/Gitleaks PASS, merged `3b95090`; physical device NOT RUN.** No claim of recovery for #GP/#PF/#DB/#BP with corrupted stack. [Proof](../M5_USER_BAD_DE.md).

## M5 Web Live — public GitHub Pages HTML-derived Ring3 guest (merged PR #96)

Dedicated static path `/html-kernel-os/live/` uses the already pinned x86-64 v86 WASM browser emulator with a **new real M5 native BIOS ISO** built from `examples/kernel.html` and the separately compiled `examples/user-programs/html-u64-report.html` user program. Unlike the original M2 Boot Lab, a live COM1 form sends genuine UART bytes to `help`, `ls`, `cat`, `run /apps/hello.hke` and `exit`. The Pages workflow builds the ISO and SHA-256 manifest and verifies the **exact published ISO** with real CPU QEMU two complete boots, HTML-derived U64 numeric COM1 output, exit code 7 and six-frame user memory reclaim. Browser frontend separately hashes source+ISO, displays actual VGA and real COM1 bytes (not fake playback), and honestly states the source language needs compilation. Real QEMU test PASS locally; **Chromium 158 local browser execution VERIFIED** on the exact locally served ISO/manifest: SeaBIOS VGA, UART prompt, help/ls/cat, two actual Ring3 HTML apps with UINT64_MAX/exit7/frame reclaim and native `exit`; 390px responsive VGA 4:3 and dark mode observed. **PR #96 exact-head QEMU CI/Gitleaks PASS, merged `b1aad1e`; actual public GitHub Pages `https://eun-si123.github.io/html-kernel-os/live/` deployed successfully (run `45153958869`) and independently Chromium-tested with real SeaBIOS→COM1→two HTML-derived Ring3 U64/exit7/frame-reclaim runs→native kernel exit.** The default browser ISO does not enable unverified x2APIC; the existing M5-E2 timer proof is not claimed for this page. This is neither standard HTML directly executed on CPU nor a secure arbitrary-user-code sandbox; M6 physical machine is NOT RUN. [Web live scope and tests](../M5_WEB_LIVE.md).

## M5-E3-G CPU #GP with poisoned user stack (local fix branch)

Confirmed original fatal case: genuine CPL3 `xor RSP,RSP; OUTB 0xE9` raises hardware #GP vector13, error0 and exits the entire QEMU guest with code45. M5-E3-G adds a separate pure owner gate for the exact **48-byte error-code CPU frame** (error word at TSS.RSP0−48, saved five-word IRET frame at −40) rather than applying the earlier 40-byte #UD/#DE logic blindly. Only a known live task with invalid saved user RSP and matching CPL3 selectors, private/supervisor CR3, six frames and bounded code RIP is retired; COM1 shell survives. Three full native QEMU x2APIC boots each retire 4 independent #GP apps and run 5 healthy HTML user programs, with separate no-timer and legacy fatal negatives; GCC UBSan pure policy negatives PASS. **Local evidence only; exact-head CI, merge and physical PC NOT YET VERIFIED.** #PF IST2, #DB/#BP and general untrusted sandbox support remain OPEN. [Details](../M5_USER_BAD_GP.md).

## M5 Web-Live B — read identical original HTML from real kernel ROMFS (feature branch)

The dedicated Pages ISO now includes the exact byte-for-byte HTML user source at `/source.html` via a temporary bounded ROMFS root; the same source is compiled into `/apps/hello.hke`. The live browser sends a real UART `cat /source.html` and compares the returned guest CPU bytes, not a JavaScript rendering, with the independently downloaded SHA-256-checked HTML. Actual local QEMU **two full boots**, each reading the exact ROMFS bytes and running Ring3 HTML twice, PASS. Actual local Chromium 158 on the isolated 390px preview **booted**, emitted real COM1 matching the exact HTML bytes (`ISO 내부 HTML: 실제 ROMFS 읽기 · 바이트 완전 일치`), then launched the HTML-derived Ring3 app with `UINT64_MAX`, exit code 7 and 6-frame reclaim: PASS. Branch still requires exact PR-head CI, merge and separate PUBLIC Pages verification; no standard HTML interpreted directly by the CPU. [M5 Web-Live evidence](../M5_WEB_LIVE.md).

## M5-E3-H genuine poisoned user-stack CPU #PF on TSS IST2 (local branch)

Confirmed fatal native QEMU on merged pre-fix main `dfd9cb3`: after a CPL3 app corrupts its saved user RSP and reads supervisor kernel memory, CPU truly delivers #PF error5 with `M3_IST_PF_STACK_OK` and CR2 `0xFFFFFFFF80001000`, but the kernel previously aborted with QEMU exit45. M5-E3-H independently validates a **six-qword CPU error-code + IRET frame** relative to trusted **TSS.IST2** (not RSP0), current PF handler stack, CPU privilege selectors, full owner CR3 and saved kernel stack, six live pages, known user image code RIP, intended RFLAGS and poisoned user RSP. Only CPU error5 with supervisor high CR2 and CPU error7 write to known private RX code may use this specific second-chance fallback. Three complete x2APIC QEMU BIOS boots each retired 4 bad-RSP #PF5 + 1 #PF7 apps, then launched 6 healthy HTML user apps and 1 real timeout; separate no-timer mode and legacy M5-C1 fatal #PF, error4 fatal #PF negatives PASS. GCC UBSan O0/O3 rejects forged IST2/frame/CR2/privilege/owner/flags. **Local real CPU proofs PASS; exact PR-head CI/merge and physical hardware NOT VERIFIED**. See [M5-E3-H evidence](../M5_USER_BAD_PF.md).

## M5-E3-I true CPU CPL3 #DB/#BP with corrupted user stack (local feature branch)

Confirmed pre-fix QEMU fatal exit45 on genuine ring3 `xor RSP,RSP; ICEBP` (#DB vector1) or `xor RSP,RSP; INT3` (#BP vector3), where CPU-saved RIP is exactly one-past loaded code and the initial strict user-stack guard rejects corrupted RSP. An independent exact **40-byte five-qword** CPU TSS.RSP0 trap frame plus active process/CR3/six-live-page/selector/IF/flags/supervisor-stack owner check allows only true vectors 1 and 3; a local proof copy recognizes trap-specific code-end RIP without allowing fault vectors to return into out-of-bounds code. No victim's corrupted RSP is dereferenced and the existing no-return trusted supervisor handoff resumes the live COM1 shell. Real QEMU with actual x2APIC: **three full boots × (5 genuine #DB/#BP trap retirements + 6 healthy native HTML app reruns + genuine spin timeout)**, plus no-timer E1, legacy M5-C1 fatal #DB and DPL0 INT3→#GP, GCC UBSan O0/O3 forged-frame/owner negatives PASS. **Local tests PASS; exact PR-head CI/merge and physical PC NOT VERIFIED.** [Proof](../M5_USER_BAD_TRAP.md).

## M5-C1 CI ELF symbol-inspection runner timeout hardening (local feature branch)

Confirmed intermittent GitHub-hosted `main` failure in **two independent Validate runs**: `45156396971` on `dfd9cb3` and `45162389643` on `61a38f0` both stalled at `nm <small original.elf>` and failed the hard 20-second `subprocess.TimeoutExpired` budget, despite complete exact PR-head QEMU and Gitleaks checks passing; the first main failure succeeded on the exact-head failed-job rerun. `scripts/test_m5_user_loader.py` now wraps only this mandatory small-ELF symbol check in **at most two independent 20-second `nm` executions**, retries once only on a real TimeoutExpired, does not retry/suppress a nonzero exit and fails after a second stall. Original banned hardcoded-image symbol denial is retained, and positive required `htmlk_m4_user_enter`/`htmlk_m4_user_return` names are now asserted to make empty/stripped `nm` output **fail closed**. New host mocked timeout/nonzero negatives + actual GCC-produced ELF symbols and the original complete **native M5-C1 QEMU ROMFS/HKEX/CPU-syscall/fault acceptance** PASS locally. **Exact GitHub PR-head CI and merge still require verification**; do not call the recurring runner race fixed globally after a single green run. [M5 user loader contract](../M5_USER_LOADER.md).

## M2-UX1 human + agent language usability tooling (merged PR #103)

The existing source-to-native compiler now has a separate **read-only validation frontend** in `scripts/htmlk_check.py`, with human filename/line/column/caret and deterministic typo hints, machine `--json` version-1 diagnostic records, and a discoverable `--describe --json` supported 16-tag grammar/attribute/parent/limits contract generated from the actual tables in `compiler/language.py` (no second parser). New `examples/human-agent-hello.html` compiles with identical typed semantics on kernel, Linux and user targets. Local tests check real Linux output 3/3/3/4294967296, and actual native QEMU twice runs the same HTML-derived Ring3 program, reclaims its task pages, and proves source count 3→5 changes both ISO bytes and native CPU output. Invalid typo, attributes, user budget, UTF-8, nonexistent file, symlink and oversized input return stable JSON/nonzero and no generated artifact. **Native QEMU and exact PR-head CI/Gitleaks PASS, merged PR #103; any measured human usability study NOT YET RUN.** No standard browser HTML or arbitrary code trust claim. [M2-UX1 scope](../LANGUAGE_HUMAN_AGENT.md).

## M5 Web-Live C custom locally compiled HTML user programs (local feature branch)

The dedicated static Pages M5 `/live/` browser page is extended with **two local-only File inputs**: choose an ISO compiled from edited HTML via new `scripts/build_live_site.py --source my-program.html`, optionally choose its original HTML source. The page limits local ISO size to 64KiB–16MiB and checks ISO9660 magic `CD001`, computes SHA-256 of the selected bytes (consistency only), boots the **actual selected ArrayBuffer** with existing pinned v86 x86-64 and no virtual guest network/host disk, and sends the same true COM1 commands. If a matching HTML is selected, `cat /source.html` compares *actual guest CPU UART bytes* to the selected source; local HTML without ISO is explicitly rejected as **not compiled**. Actual local native QEMU first verified an **edited 64-bit value `12345678901234567890`** and **exit code 9** twice with six-frame reclaim, with original value absent. Isolated Chromium local preview simulated the standard input File change path with a true custom HTML-compiled ~4.2 MiB ISO and source; guest was observed booting and returning the same changed CPU output/exit9 plus exact ROMFS raw source. The native OS file chooser UI itself is not automated; actual PR-head CI/merge/public Pages upload behavior still PENDING. **This is NOT a live in-browser compiler**, does not authenticate or sandbox arbitrary ISO images, and physical M6 remains NOT RUN. [Proof and safe boundaries](../M5_WEB_LOCAL_ISO.md).

## M2-UX2 one-command native HTMLK build/run and exact HTML source proof (merged PR #106)

New `scripts/htmlk.py` exposes a human and agent-friendly `check`/`describe`/`run`/`build` entrypoint without a competing language grammar. Actual native Linux ELF executes the existing `examples/human-agent-hello.html` and returns `3`×3 and `4294967296`; `--json` returns stdout, exit code and compiler C SHA-256. `build --target user` generates the same HKEX bytes as the existing canonical builder; existing output and symlink destinations fail closed without explicit `--force` (which still rejects symlinks), invalid input creates no artifact. A real simultaneous 2-process build of the same path permits exactly one winner via atomic no-clobber filesystem creation; the loser never overwrites the native ELF. A verified compiler-ABI edge was discovered by real QEMU: independently passed `--user-app-image` retains the assembly syscall limit, so a large HTML u64 report was rejected. New opt-in `--user-app-html-proof SOURCE` **rebuilds byte-identical HKEX from a snapshot of the supplied HTML** and only then enables HTML-native u64/multi-report/exit code without relaxing legacy images. Actual QEMU boots **CLI-built original HKEX twice** with 6-frame reclaim, original-no-proof negative guest with syscall denial/reclaim, changed-count HTML produced different native HKEX/ISO/CPU output; mismatched source, tampered bytes, symlink/missing proof and incompatible modes rejected before generating ISO. Local tests PASS; **exact-head PR CI/Gitleaks PASS and merged PR #106; M6 hardware NOT YET VERIFIED**. [CLI commands and explicit trust boundaries](../LANGUAGE_HUMAN_AGENT.md).

## M2-UX3 nonkernel `<program><main>` source syntax (merged PR #107; native QEMU + CI PASS)

A user-facing naming problem was verified: both Linux and Ring3 app examples previously had to begin with `<kernel><onboot>`. `compiler/language.py` now recognizes strictly paired `<program><main>` as aliases **only at the source surface**, canonicalizes them into the same already checked `kernel/onboot` AST nodes, preserves exact original raw closing tag checks/line positions and records the root mode so `compiler/htmlk.py` explicitly rejects `<program>` on the privileged kernel target. No second parser or unsafe runtime code. The source fixture `examples/human-agent-program.html` contains a typed function, loop, variable, numeric reports; compared with canonical legacy tags it generates **identical C source for both native Linux and Ring3 user targets** and runs as real x86-64 Linux ELF (`6`×3, `4294967296`). Real QEMU loads the HTML-generated user HKEX twice from ROMFS, reclaims six frames each, accepts changed `count=5` in a distinct ISO and produces genuine COM1 `10`×3 instead of `6`×3. Mixed tags, unclosed tags, nested aliases, invalid attr/type/loop, and kernel target rejected. **Local unit/native QEMU and exact PR #107 CI/Gitleaks PASS, merged. Real hardware M6 NOT RUN**. [M2 source ergonomics](../LANGUAGE_HUMAN_AGENT.md).

## M2-UX4 GitHub Pages local source editor (PR #108 merged; public Chromium verified)

The dedicated Live Lab now offers a **real HTML source editor** before the native VM; editing changes only a local textarea and **does not assert compiled execution**. The editor counts UTF-8 bytes (max 4096 original source ROMFS file), blocks empty/oversize download, saves exact edited bytes as `htmlk-program.html` via a browser Blob, offers the actual local `build_live_site.py --source` command (manual copy fallback), and keeps existing local ISO upload/CPU boot separate. Node validates ASCII/Hangul/emoji byte boundaries and the actual exported template. Actual local Chromium mobile 390px verified zero horizontal overflow, modified source Blob bytes exact, 4095 accepted vs 4098 rejected, not-booted CPU status unchanged. Native QEMU built **the actual JS editor template** into BIOS ISO and ran the new Ring3 app with real numeric output `2026`, exact ROMFS source readback and frame reclamation; modified source `2031` built a different ISO and changed real CPU output. Static test, Node and native QEMU CI + Pages gates added. Custom `build_live_site.py --source` manifests no longer misleadingly assert the default `EXIT_CODE=7`; the published default source still declares the known exit7 marker, and both cases have tests. **Local tests and PR #108 exact-head CI/Gitleaks PASS and merged; public Pages editor VERIFIED in actual Chromium, physical M6 remains unverified.** [M2 web editor & boundaries](../M2_WEB_EDITOR.md).

## M2-UX5 typed compiler-backed editor LSP (PR #109 merged; actual LSP subprocess + CI PASS)

`python3 scripts/htmlk_lsp.py` is an in-memory, bounded JSON-RPC stdio Language Server Protocol adapter to the existing `compiler.diagnostics.check` / typed `compile_html` validation and canonical 18-tag tables. It exposes target-specific errors, stable hints, UTF-16-correct positions even with emoji, tag and attribute completion, hover and agent metadata through `htmlk.describe`. No execution or duplicate syntax parser. Maximum 16 documents, 128KiB per document, 512KiB wire frames and 4KiB header; invalid framing closes fail-safe. Real server subprocess protocol regression covers lifecycle, stale edits, target switch, malformed frames and actual compiler errors. **Local LSP test PASS; PR #109 exact-head CI/Gitleaks PASS and MERGED; IDE plugin, browser compilation and M6 hardware not claimed.** [Setup](../M2_LANGUAGE_LSP.md).

## M5 Web-D real early BIOS/COM1 capture and replay (PR #110 merged; public Chromium verified)

`site/live/journal.mjs` records actual v86 `screen-put-char` BIOS/VGA cells and newline-completed genuine `serial0-output-byte` CPU COM1 output, with a bounded 240-entry/240-char plain-text journal; host lifecycle markers are distinguished, early VGA listeners are registered **before VM CPU start** by switching to `autostart:false` followed by `machine.run()` on emulator-ready. Browser UI supports journal-only speed, pause, step, and timeline scrub, without slowing real CPU or fabricating guest output. VGA canvas no longer capped at 545px and in actual Chromium fills its 712px panel. Live Chromium real browser VM boot captured SeaBIOS, Booting from DVD/CD, M3_IDT_READY, M5_CONSOLE_READY, then successfully replayed recorded events without affecting live `M5_PROMPT>` guest. Real VGA partial-line dedup and invalid event rejection proven in independent Node tests. **Local implementation/browser PASS; PR #110 exact-head CI/Gitleaks and public Pages Chromium BIOS/COM1/replay/native Ring3 execution PASS; M6 hardware NOT RUN.** [Reproduction and limits](../M5_WEB_BOOT_JOURNAL.md).

## M2-UX6 compiler-derived public grammar reference (PR #111 merged; public schema+browser verified)

The typed HTMLK compiler's existing `describe()` now includes effective `<main>` parent aliases for statements allowed under canonical `onboot`, accurately reflecting unchanged source semantics. `scripts/build_public_language_grammar.py` exports bounded 32KiB deterministic `htmlk-language.json` (16KiB at that merge; raised in the #296–#310 sync below) with 18 tags, allowed/required attributes, types, limits and compiler source SHA-256; the GitHub Pages build generates/publishes those exact bytes. The Live editor's new `site/live/grammar.mjs` can lazily fetch and search the read-only schema and display it safely via `textContent`, without implementing a second language parser/DOM execution. Native Linux and Ring3 alias C codegen parity preserved; Python/Node tests confirm deterministic artifact, invalid inputs, schema validation, parent search and no symlink overwrite. **Local+PR #111 exact-head CI/Gitleaks PASS, merged. Public Pages schema HTTP 200, 18 tags and actual Chromium search + guest boot PASS. External usability study and M6 hardware NOT RUN.** [Reproduction](../M2_PUBLIC_LANGUAGE_GRAMMAR.md).

## M2-UX7-A actual Python HTMLK→C compiler in browser WebAssembly (local implementation; CI/merge/public pending)

The Live editor can start a **real isolated Pyodide 0.29.5 Web Worker** on explicit click, byte-verify the same **eight** canonical Python compiler modules (including the `<import>` resolver `modules.py` that `compiler.diagnostics` imports and `value_types.py`, split out of `language.py` in PR #316) from deterministic per-file SHA-256 manifest and call the same typed `compiler.diagnostics.check`/`compile_html` user target; the exact emitted C is displayed and downloadable. One Worker per request; 4KiB input and 128KiB C output bounds; up to 90s timeout; edits and reset invalidate stale C. Local actual Chromium independently compared the real exported HTML editor template `2026` and changed `2031`: generated C SHA-256 exactly matched native CPython for both (different hashes) and `<prnit>` was rejected as `HK101_TAG` line5/column5 with `<print>` hint and no output. Source files are copied byte-for-byte at Pages build and hash checked before Python imports. **Local browser + unit tests PASS; exact PR-head CI, merge and public Pages deployment NOT YET VERIFIED.** This generates C only, NOT browser-native x86 ELF, HKEX/ISO or actual changed guest CPU output from in-browser build. External CDN runtime is a known trust/privacy constraint; M5 security and M6 physical tests still open. [Reproduce](../M2_BROWSER_COMPILER_C.md), [Issue #112](https://github.com/Eun-si123/html-kernel-os/issues/112).

## M2-UX7-B1 native TinyCC x86-64 user backend (local experimental branch; CI/merge NOT YET VERIFIED)

An explicitly selected Linux-side TinyCC 0.9.27-compatible compiler can convert the **existing typed HTMLK-generated user C** to ELF64 x86_64, with exact compiler-known C ABI compatibility for terminal `UD2` and static read-only text `.rodata`, no libc/host includes, and strictly reject absolute relocations, writable data, unsupported ELF sections or exceeding the existing one-page executable limit. It packages the existing checksum-protected HKEX and requires a **byte-exact same-source/same-backend rebuild** before the native kernel enables HTML text/u64 syscall ABI. It cannot impersonate GCC proof or boot without an M5 guarded x2APIC timeout. Local real QEMU `qemu64,+x2apic` independently ran six HTML sources (text, repeated text/number, full unsigned u64, user function, checked array/while/large division, HTML value changed to 2031), each ending with live shell and reclaimed pages; wrong source, GCC proof impersonation, no-timer config and malformed input rejected. This is **NOT** a browser TinyCC/ELF/HKEX/ISO compiler: no browser WASM TCC port exists. [Exact commands, limitations, proof](../M2_TCC_NATIVE_PROOF.md), [Issue #112](https://github.com/Eun-si123/html-kernel-os/issues/112).

## M2-UX7-C1 real browser x86-64 HKEX code generator (bounded stage 2 of #112)

`site/live/x86.mjs` is a real x86-64 encoder and code generator that consumes the bounded IR JSON exported by `scripts/ir_export.py` from the canonical typed front end (`compiler.ir`) — no second parser, no sample-specific output, no guest markers. In the existing Pyodide Worker it now produces actual machine code and the existing 32-byte HKEX container, downloadable as `htmlk-generated-user.hke`; the page re-validates magic/version/offset/length/FNV before offering it. Emitted scope: typed u32/u64/i32/i64 arithmetic with the contract's wrap/truncate/`INT_MIN`-division rules, unsigned bitwise and capped shifts, comparisons and `and/or/not`, `if/else`, `repeat`, `for`, `while` with static cap, `break/continue`, checked zero-initialised arrays with runtime bounds traps, bounded functions with up to four parameters, text/signed/unsigned reports and `<halt code>`. Images use only position-independent code, `rdi/rsi/rdx/rcx` arguments, and the kernel's register-only `int 0x80` ABI (0 probe, 1 exit, 2/4 report, 3 text, 99 abort); unknown IR, out-of-range literals, oversized text, oversized frames and code > 4064 bytes fail closed with `HKX_*` codes. Local evidence: 300/300 randomised typed programs matched an independent semantics model on Unicorn-executed machine code, five fixtures executed instruction-by-instruction under the kernel's exact two-page layout, pinned image SHA-256 unit tests (`tests/test_browser_hkex_backend.py`, `scripts/test_browser_hkex.mjs`). Native proof: `--user-app-js-proof` recompiles the snapshot and refuses the ISO unless every byte matches, then `scripts/test_browser_hkex_qemu.py` boots real `qemu64,+x2apic` guests and compares against a GCC image of the same source. **Public Pages verified 2026-12-12 on `a90f224`**: the live `/live/` page compiled the default template to real C SHA-256 `c776330a…` and a 156-byte HKEX (code 124 bytes, FNV-1a `58271f4d`, SHA-256 `7089af04…`) whose download matched the offline build; two defects that only the public run exposed (empty `__init__.py` rejection, a doubled escape in the Worker's Python glue) are fixed with regression tests. **Stage 3 (loading a browser-built image into the guest) is now implemented as an in-memory ROMFS patch — see the M2-UX7-E section below. Still NOT implemented: creating a new ISO file in the browser, arbitrary-image attestation, sandbox claims, and low-RAM/mobile measurement.** [Evidence and limits](../M2_BROWSER_HKEX.md), [Issue #112](https://github.com/Eun-si123/html-kernel-os/issues/112).

## M2-UX7-E browser-generated HKEX executed in the published guest (stage 3 of #112)

The `/live/` page can now run the image it just compiled on the emulated CPU, **without building an ISO and without changing `boot/`**. `site/live/hkex-iso.mjs` re-reads the published `html-kernel-live.iso` as ISO9660, finds `/boot/kernel`, parses its ELF64 program headers, locates the ROMFS file-table record for `/apps/hello.hke`, and rewrites **only** that record's byte length, data pointer and bytes in a memory copy. Images that fit the pinned 128-byte slot stay in place; larger ones (the browser emitter always emits at least ~140 bytes, so in practice all of them) are written into the unused tail of a PT_LOAD segment's last page — a page the loader maps but no section owns — and that segment's `p_filesz`/`p_memsz` are extended by the exact byte count so the loader fills it. The pinned bytes are zeroed. ISO9660 metadata, the kernel text, Limine files, every other ROMFS file and the visitor's file on disk are unchanged; the module re-parses the patched buffer and byte-compares every other ISO entry before returning it, and refuses anything that does not match the expected ISO/ELF/ROMFS/HKEX shape with a named `HKI_*` error (max 3,904-byte slot, i.e. 3,872 code bytes, in this pinned kernel). The page then boots the patched buffer with the same pinned v86 x86-64 machine, waits for the kernel's own `M5_PROMPT> `, sends `run /apps/hello.hke` over real COM1, and reports only what the guest UART returned.

Real local Chromium (headless Chromium + the page's own v86 WASM, 2026-12-13): compiled template → 156-byte HKEX, patched ISO SHA-256 `bcb5f278…`, guest COM1 `M5_C_ROMFS_PROGRAM_LOADED`, `M5_C_USER_PAGES_READY`, `M5_C_RING3_STACK_OK`, `M5_C_USER_VALUE=2026`, `M5_C_RING3_EXIT_OK`, `M5_C_USER_FRAMES_RECLAIMED`, `M5_RUN_DONE`. Editing only `2026`→`2031` produced a different image SHA-256 (`d106e1af…`), a different patched ISO (`49c03aa4…`) and real guest output **2031 with the `2026` absent**; a broken `<prnit>` source disabled the run button. A tampered pinned image (one flipped code byte, checksum now wrong) makes the real kernel answer `M5_ERR_BAD_EXEC` and keep the shell alive. Node unit tests (`tests/test_site_live_hkex.py`) cover in-place and segment-tail placement, stability, and the `HKI_*` refusals on a synthetic ISO/ELF/ROMFS fixture. **Not implemented / not claimed:** new ISO file creation, arbitrary-image attestation, a sandbox for untrusted code, low-RAM phone measurement, and mobile/other-browser verification of this panel; the kernel and bootloader are still the prebuilt pinned ones. [Evidence and limits](../M2_BROWSER_HKEX.md).

## M2-UX8 optional local integer annotations (development branch)

Local proof: 267 Python tests, four Node grammar tests, native Linux 6/0, two native kernel QEMU boots (6/0 and 10/0), two Ring3 QEMU boots with four total app executions and frame reclamation. Old explicit and equivalent inferred source produce identical C for all three targets. Exact PR-head CI, merge, public browser and hardware NOT yet verified. [Contract](../LANGUAGE_HUMAN_AGENT.md#m2-ux8-optional-local-integer-type-annotations-development-branch).

## M2-UX9 entrypoint lexical scopes and identifier hygiene (development branch)

Native Linux reproduced an old incorrect loop-variable output 10 vs expected 12; fixed output 12. New source with nested inferred locals, arrays and formerly colliding names produces 26/9/12, edited source 30/15/12 in Linux GCC O0/O2 UBSan and real QEMU kernel and Ring3 (two boots each, four app runs with reclaim). Existing static bounds remain. CI, public browser parity and hardware not yet verified. Generated C hashes intentionally change, requiring source-attested artifacts to be rebuilt with the matching compiler.

## M5-E3-J owned nonpresent guard-page fault retirement (merged PR #120)

Pre-fix QEMU exits 45 on real user #PF4 with bad RSP at the adjacent unmapped stack guard. Extend the existing exact IST2 and owner checks only to that page for data read/write errors 4/6; no mapping, dereference or instruction retry. Local GCC UBSan O0/O3, actual no-timer and x2APIC QEMU evidence in [M5-E3-J](../M5_USER_GUARD_PAGE.md). Exact PR-head CI and Gitleaks passed; merged as 467d013. General M5 security and M6 hardware remain open.

## M5-E3-P owned CPL3 GDT selector #GP error word (2026-12-12)

Pre-fix main `bdd950a` reproduced a whole-kernel fail-stop: a trusted CPL3 HKEX program executing `movw $0x10,%ax; movw %ax,%ds` raises a genuine CPU #GP vector 13 with legacy selector error word `0x10`, and the shell died (BIOS QEMU exit 45, `M3_EXCEPTION V=0D`, `M3_ERROR=0x...0010`) for **both** an intact and a poisoned saved user stack. The existing #GP gate admitted only error word 0. New pure `htmlk_m5_gp_selector_error()` admits exactly the 16-bit GDT/LDT selector form (EXT=0, IDT=0, non-zero index) for vector 13 only, in the strict frame policy and the poisoned-RSP wrapper; every other non-zero error word, CPL0 origin, wrong CR3, forged frame and legacy mode remains fail-stop. Markers `M5_E_USER_GP_SEL` / `M5_E3_USER_GP_SEL_BAD_RSP_RETIRED`. Local no-timer and 3× real q35 `qemu64,+x2apic` QEMU boots retire 1 intact-stack and 3 poisoned-stack selector tasks with six-frame reclaims and healthy HTML reruns plus a real timer expiry; legacy non-opt-in M5-C1 still exits 45. Host GCC UBSan O0/O3 positives/negatives PASS; trusted compile-time images only, no untrusted-program sandbox or physical hardware claim. [Proof](../M5_USER_BAD_GP.md).

## M5-F6 signed native HTMLK user numeric reports (development branch)

Shared typed compiler accepts signed i32/i64 on Ring3 using opt-in register-only syscall ID4; unsigned ID2 remains unchanged. Real native Linux and QEMU signed extrema, mixed eight-call cap/ninth rejection, source mutation, timeout/reclaim and legacy denial evidence: [M5-F6](../M5_HTML_I64_OUTPUT.md). Public browser and hardware not verified; exact CI pending.

### M2-UX11 — bounded language ergonomics (development branch)

Inclusive literal for, checked array literal initialization and simple app implicit main are implemented without raising the existing limits. Local Linux GCC O0/O2 UBSan, source-mutated kernel and guarded Ring3 QEMU, and actual Chromium Pyodide parity (16/16) passed. Six fixed examples shrink from 1,074 to 731 UTF-8 bytes and all 18 reference programs (legacy/current/Python) execute correctly; this is not a human or LLM usability study. PR CI, merge and public deployment are separate gates. [Exact contract and reproduction](../M2_LANGUAGE_ERGONOMICS.md).

### M2-UX12 — candidate function evaluation (development branch)

A local opt-in Linux evaluator tests actual native HTMLK and restricted Python
functions on independent inputs rather than accepting a constant printout.
Ten reference functions passed 328 input checks; two constant-answer controls
failed, and actual namespace/resource controls were exercised. Trial-summary
tests preserve missing, provider and infrastructure failures. No model
provider call, paid usage, human usability result, or token measurement is
claimed. [Reproduction and boundaries](../M2_FUNCTION_EVAL.md).

### M2-UX13 — bounded model trial execution (development branch)

Dry-run plan and opt-in loopback API client connect the existing grader to
matched model/condition trials. Local synthetic HTTP integration exercised
21 requests with one deliberate failure/repair, and a 429 stop control.
These are transport/grader checks, not real-model results. Actual model
access remains blocked; no compiler/kernel/Pages changes in this slice.
[Exact scope and reproduction](../M2_MODEL_TRIALS.md).

### M2-UX14 — branch-sensitive static bounds (development branch)

The compiler now takes independent work/output maxima across mutually
exclusive branches, including expanded typed function costs, without
changing the existing resource limits or validating fewer paths. Literal
cast array indices follow the existing integer conversion contract; runtime
guards are retained. Local 311 Python and 44 script tests passed, actual
Chromium parity 20/20, 54 previously accepted example-target C outputs
byte-identical, and actual kernel/Ring3 QEMU fixtures passed. CI/merge
and physical hardware are separate gates. [Contract](../M2_STATIC_BOUNDS.md).

### M2-UX15 — literal arithmetic index validation (development branch)

Constant integer index arithmetic uses native width/wrap semantics after
type validation, rejecting provably out-of-range accesses without removing
runtime guards. Actual native arithmetic agrees on 201 deterministic
expressions, 56 existing example/target generated-C outputs are unchanged,
and the new real kernel/Ring3 fixture reports 99 with two Ring3 runs and
frame reclamation. Local Python 316/316, scripts 44/44 and Node 8/8 passed.
No general range inference, model usability trial, physical hardware or
public deployment claim. [Contract](../M2_STATIC_BOUNDS.md).
Actual Chromium/Pyodide compiler parity: 22/22 fixtures.

### M2-UX16 — first-run starters and one failure contract (merged PR #165; exact PR-head CI and newest main CI PASS)

`python3 scripts/htmlk.py starters [--json]` lists five templates under
`examples/starters/` and `htmlk new [template] --out PATH` writes one of them
byte for byte. Every template is compiled by the canonical typed compiler for
each target it declares (`kernel`, `linux`, `user`) before the catalog is
served or a file is created, so a beginner's first file already compiles and
an agent reads the declared printed values instead of guessing them.

Failures of `run`, `build`, `bundle` and `new` now return exactly the
`check --json` version-1 document (`file`, `target`, `source_sha256`,
`generated_c_sha256`, `diagnostics`) and the same
file:line:column/source-line/caret/hint text, instead of a shorter,
positionless record. New misuse codes are `HK004_TEMPLATE` (unknown or
non-compiling shipped template, with the real choices in `hint`),
`HK006_DEST` (an existing file, symlink or missing directory is never
replaced or created) and `HK310_TOOLCHAIN` (a host tool such as `gcc` is
missing; source checks never need it). Copying a template, checking the
copied file for every declared target, a real Linux run of each created file
and a real Ring3 HKEX build of a created app are asserted. `Validate prototype`
(with the full native QEMU suite), `CodeQL`, `Gitleaks`, `Agent standards
integrity` and dependency review passed on the exact PR head `132316c` and
again on newest `main`; actual QEMU boots and human/agent usability
measurements remain separate gates.
No new grammar, parser, interpreter or relaxed validation is added.

### M2-UX17 — canonical `htmlk fmt` formatter (merged PR #170; exact PR-head CI and merged main CI PASS)

`python3 scripts/htmlk.py fmt` gives HTMLK source one deterministic layout
without becoming a second parser: the canonical front-end validates the file
first, and the formatted text is only printed or written after it is proven
equivalent. `--check` reports a unified diff and exits non-zero for CI and
agents, `--write` replaces only regular files atomically, and `--json` returns
one version-1 document whose failing entries are exactly the `check --json`
shape.

Four properties are verified before any output: the source is accepted by
`compiler.language.parse`; it compiles for at least one real target
(`--target` names one, `--fragment` is the single opt-out for a library
application that needs `htmlk bundle`); the formatted text reparses to the
identical typed tree, the identical N0 typed IR and byte-identical generated C
for every accepting target; and formatting is idempotent. `<print>` output
bytes, attribute order and values, comments and the `<program>`/`<main>`/`<for>`
spelling are preserved; only layout, entity spelling and line endings are
canonicalised.

Invalid syntax, DOCTYPE, malformed UTF-8, symlinks, directories and files
edited after being read fail closed through the shared diagnostic contract
(`HK101_TAG`/`HK106_DOCUMENT`/`HK002_UTF8`/`HK003_FILE`, plus `HK007_FMT`,
`HK008_FMT_EQUIV`, `HK009_FMT_WRITE`), and one broken file in a `--write` batch
leaves every file unchanged. Local evidence: `tests/test_htmlk_fmt.py` (26
tests) formats all 31 files under `examples/` (the five starters included), of
which 29 are canonical programs whose target output is byte-identical before
and after formatting; the two library fragments stay refused without
`--fragment`, one because it is not a standalone document and one because it
compiles only after `htmlk bundle`. `Validate prototype` (464 Python tests plus
the native QEMU suite), `CodeQL`, `Gitleaks`, `Agent standards integrity` and
dependency review passed on the exact PR head `7ecdbbf` and on merge commit
`34ff150` in `main`; a QEMU boot of a formatted program and any measured
human/agent usability study remain separate gates.

### M2-UX18 — error catalog `htmlk explain` (merged PR #173; wired into the LSP by PR #186)

`python3 scripts/htmlk.py explain <CODE|--list> [--json]` explains one
`HK*` diagnostic without compiling anything: the meaning in plain language,
the situations that produce it, the fix, related codes and documents, and a
minimal failing example beside a minimal fixed example. A bare numeric prefix
(`HK101`), a lowercase code and `--json` all resolve to the same version-1
document; `--list` gives `count` and one record per code. An unknown code is a
tooling misuse (`HK005_EXPLAIN`) reported through the same version-1 failure
document every other command uses, with the closest codes in the hint.

Every source example is a real HTMLK program checked by the same typed
compiler: the failing one must produce that code with the recorded line,
column and hint, and the fixed one must compile cleanly. Input, command,
formatter, toolchain and editor-protocol codes are exercised through their own
real path instead (a Latin-1 file, `htmlk new`/`fmt` commands, a symlink handed
to the atomic write guard, a missing `gcc` on `PATH`, a seventeenth LSP
document). `tests/test_htmlk_explain.py` (14 tests) verifies all 24 codes and
scans `compiler/` and `scripts/` so an emitted `HK*` literal cannot ship
unexplained. Two existing codes became reachable: the root `arch` rejection
now has its own message (`HK104_ARCH`), and a symlink source is `HK003_FILE`.
Merged as PR #173; PR #186 then exposed the same catalog through the editor
protocol (see the section below), and any QEMU or measured usability evidence
remains a separate gate.

### M2-UX20 — flat branch chains `<elseif>`/`<elif>` (merged PR #207; exact PR-head CI and merged-main CI PASS)

`<elseif test="...">` (alias `<elif>`) is a statement-level continuation of the
`<if>` before it, and a statement-level `<else>` closes the branch directly
before it (so a two-way branch may be flat or nested). The parser
lowers the chain into the statement tree the language already had, so no second
conditional form exists below the front end: generated C is byte-identical to
the hand-nested `<else><if>` spelling for `kernel`, `linux` and `user`, the
typed IR lowers to the same nested `IfIR`, and the direct x86-64 backend emits
unchanged branches. The existing nested `<else>` inside `<if>` keeps its
meaning, so older sources parse and generate identical code.

Placement is checked as it is read: `<elseif>` must directly follow an `</if>`,
`</elseif>` or `</elif>` in the same block, it cannot follow the branch's final
`<else>`, and a statement-level `<else>` is the last element of the branch it
follows. All of those failures are one positioned code, `HK108_CHAIN`,
cataloged in `htmlk explain` with a fix hint;
`test`, attribute, text and duplicate-`<else>` rules are the shared ones.
`describe()`, the public grammar JSON and the LSP expose `<elseif>` with
`<if>`'s parents and `test` as its only attribute, and `<elif>` as an alias
rather than a second tag.

Bounds keep their shape: every branch is one `ast_nodes` element and one
`open_elements` level (nesting cost two), the static work/output estimate still
counts the largest branch rather than the sum, and the 64-iteration, 16 KiB
output, array, function and Ring3 report limits are untouched.

Local evidence: `tests/test_elseif.py` (22 tests) runs the generated C under
GCC on a real host CPU and the direct backend's ELF in process with identical
bytes, compares generated C against the nested form for all three targets and
inside a function and a loop, evaluates the typed IR, and covers the
placement/attribute refusals, an eleven-branch chain that compiles where the
equivalent nesting exceeds the 16-open-element limit, the worst-branch output
budget, grammar metadata, `htmlk fmt` spelling/idempotence and
`htmlk_check --json` returning `HK108_CHAIN` with its line and column. The
example `examples/elseif-kernel.html` is in the native kernel object corpus
(`tests/test_native_kernel.py`) and the typed-IR/recorded-output corpus
(`tests/test_typed_ir.py`), and `scripts/test_else.py` grew the same Linux plus
real BIOS QEMU run for the chain and a source-mutated copy (the guest must print
the chain's branch, and the mutation must print the other one and change the ISO
bytes); that QEMU run belongs to the CI job, which has qemu-system-x86, xorriso
and gcc while this sandbox does not. `python3 -m unittest discover -s tests`
fails in this sandbox on exactly the same 34 environment-dependent tests as
unmodified `main` (UBSan runtime and the QEMU/xorriso/tcc host tools are absent
here), and on nothing else.
[Implementation, lowering and limits](../M2_BRANCH_CHAINS.md). No UEFI,
physical-hardware, Ring3 execution of this example or measured usability claim
is made.

Exact PR-head `Validate prototype` `49081214573` (10m37s, including the QEMU
steps that now boot the chain example), `CodeQL` `49081214559`,
`Agent standards integrity` `49081214534`, dependency review `49081214563` and
`Gitleaks` `49081213039` SUCCESS on head `8961fb0`; merged as PR #207 at
`58548eb`, whose five `main` workflows — `Validate prototype` `49082491183`,
`CodeQL` `49082491144`, `Publish HTML Kernel OS browser boot lab`
`49082491155`, `Agent standards integrity` `49082491152` and `Gitleaks`
`49082491182` — all succeeded. The branch was merged with `main` `d22675f`
(merge `8961fb0`, resolved against static modules, value structs and the kernel
heap), and the milestone id is M2-UX20 because the module work took M2-UX19.

### M2-UX21 — `<switch>` and struct members (merged PR #216; exact PR-head CI and merged-main CI PASS)

`<switch expr="...">` holds one typed expression and only `<case value="...">`
children plus at most one final `<default>`. The parser lowers it while it reads
it into the statement tree the language already had, so no second conditional
form exists below the front end: generated C for `kernel`, `linux` and `user` is
byte-identical to the hand-nested `<if>/<else>` spelling, the typed IR lowers to
the same nested `IfIR` chain, and the direct x86-64 backend emits the branches it
already emitted. A case value is an integer literal (decimal or `0x`, optionally
signed), values are unique after normalisation, a case never follows the
`<default>`, a switch needs at least one case, and at most 64 cases bound the
lowered chain depth. A subject that is not a bare variable or literal is bound to
one `htmlk_switch_N` temporary in front of the chain, so a call or arithmetic
subject is evaluated exactly once, as in C and Zig. Placement is checked as the
elements are read: `HK110_SWITCH` for the switch's own shape, `HK108_CHAIN` when
an `<else>`/`<elseif>` tries to continue a switch, `HK101_TAG` for a case or
default outside one; every code is in `htmlk explain` with a real failing and
fixed example.

`<function params="p:Point">` declares a by-value struct parameter: the callee
owns a copy of every field slot, exactly as a C struct argument does, so a write
inside the function leaves the caller's variable unchanged. `<array type="Point"
length="3"/>` is a fixed-length array of zero-initialised struct values;
`pts[i].x` reads one field and `<set name="pts[i].x" value="..."/>` writes it
through the same index rule and `htmlk_checked_index` guard as a scalar element,
and a whole element, a field or a number is never copied into a struct parameter
implicitly (each is one positioned message naming the parameter and type). The
generated C, the typed IR and the diagnostics are pinned by
`tests/test_switch_structs.py`, which also runs the example and a differential
corpus under GCC `-fsanitize=undefined` in CI.

The Linux optimizer invalidates adjacent load reuse at every bound label.
Computed array reads in store indices keep their source arrays in memory.
The direct IR checks calls inside field assignments and expands bounded
function work before emission, including the 20,000-step entry limit.

The direct backend now copies struct parameters and allocates every array
field. It checks a dynamic index before scaling it, and accounts for each field
in the Ring3 frame sum. `HK212_NATIVE_SCOPE` now reports a native Ring3 page
budget failure. The browser exporter still rejects these two constructs.
[Implementation and tests](../M2_SWITCH_STRUCTS.md). No UEFI, physical hardware or
measured usability claim is made.

Exact PR-head `Validate prototype` `49090654634` (10m31s, including the QEMU
steps), `CodeQL` `49090654583`, `Agent standards integrity` `49090654591`,
`Gitleaks` `49090650686` and `Reject newly vulnerable dependencies` `49090654622`
SUCCESS on head `a445909`; merged as PR #216 at `f9b2c5b`. The merge commit's own
`Validate prototype` run `49091957478` was cancelled as superseded when `main`
advanced to `b3c4fd7` six minutes later; the other four `main` workflows on
`f9b2c5b` — `CodeQL` `49091957564`, `Agent standards integrity` `49091957513`,
`Gitleaks` `49091957481` and `Publish HTML Kernel OS browser boot lab`
`49091957496` — succeeded, and `Validate prototype` `49092545755` succeeded on
`b3c4fd7`, whose tree contains the merge. The branch was rebased onto `main`
`f14a7f4` (merge `a445909`), resolved against M2-UX22 target parity, the kernel
heap and the module/heap CI records.

## M2-UX5 continuation — canonical `fmt`/`explain` in the editor protocol, and `--native` in the unified CLI (PRs #186 and #191 merged; Issues #104 / #118)

Two gaps are closed without a second parser, a second formatter, a second
diagnostic catalog or a second native backend.

**Editor protocol uses the canonical tools (PR #186, merged `cfb5097`).**
`textDocument/formatting` returns one exact full-document UTF-16 edit that is
built only after `scripts.htmlk_fmt.format_source` re-proves the typed tree, the
per-target generated C and idempotence; a diagnostic's
`textDocument/codeAction` and hover return the `htmlk explain` catalog's
meaning and fix; the `htmlk.explain` request returns the version-1 explanation
document. Fail-closed contract: `null` (no edit) for anything the canonical
front-end does not parse **and** for anything the active target does not
compile, `[]` only for an already canonical document, and new bounds of 64
characters per diagnostic code, 1600 per hover explanation and 8 code actions
per request. `tests/test_htmlk_lsp.py` **22 tests** (13 pre-existing plus 9 new
real-subprocess protocol tests), `Validate prototype`, `CodeQL`, `Gitleaks`,
`Agent standards integrity` and dependency review passed on the exact PR head
`f8a8a29` (rebased on `main` `db2d293`). That PR was limited to three paths, so
`docs/STATUS.md` was not touched there; this section records it.

**The one CLI can drive the direct x86-64 backend (Issues #104 / #118).**
`python3 scripts/htmlk.py check|build|run ... --native` selects
`compiler/native_x86.py` instead of generated C, with the same version-1 result
document on both paths. `--target linux` (default, and `run`) emits and executes
a static ELF64 executable, `--target user` emits the Ring3 `HKEX` image, and
`--target kernel` emits the relocatable ELF64 object defining `kernel_main`
(`--qemu-test-exit` mirrors `scripts/build_boot.py --test-exit` and is refused
outside that combination). No C source is produced and no C compiler,
assembler or linker is invoked for any of the three. The HKEX bytes are exactly
those `scripts/build_boot.py --user-app-native-proof` regenerates before it
grants the HTML user syscall ABI, and a `kernel` build without `--native` keeps
its previous refusal — `htmlk` never creates an ISO and never boots a kernel.
`check --native` returns the same `native` record the matching build produces,
so a check predicts the exact bytes. Failures stay normal version-1
diagnostics (`ok: false`, no artifact) and never retry through C: a source with
eight 64-element `u64` arrays is refused by the Ring3 packager for exceeding the
single 4 KiB user stack page even though the generated-C path compiles it.

Local evidence (this sandbox has **no** C toolchain, which is itself part of the
point): `python3 -m unittest tests.test_htmlk_developer_cli -q` → **24 tests**
(25 once the hint test below is added), of which the 9 new `--native` tests PASS
and the 7 generated-C tests need `gcc`
(they run in CI). Every `--native` test runs with a stand-in `PATH` whose `gcc`,
`ld`, `readelf`, `objdump` and `as` fail and record a marker, so a pass proves
the C path was not used and the refused case proves no C retry; they execute the
built Linux ELF (`3`, `3`, `3`, `4294967296`), compare HKEX bytes with
`compiler/native_x86.py --target user`, and read the kernel object's ELF header
(`ET_REL`, `EM_X86_64`, `kernel_main`) instead of running it. For
`examples/human-agent-hello.html` the CLI produced a 520-byte Linux ELF (181
`.text` bytes, entry `0x400150`, attestation offset 176) and a 207-byte HKEX
(175 code bytes, FNV-1a `c2bddee0`); for `examples/kernel.html` a 1248-byte
kernel object (`.text` 143, `.rodata` 191, 2 `R_X86_64_PC32` relocations, 1256
bytes with `--qemu-test-exit`). `python3 -m unittest discover -s scripts -p
'test_*.py'` 49 tests OK, `agent_feature_map.py validate` 43 features,
`roadmap.py --check` and `check_docs.py` pass. Exact PR-head
`Validate prototype` `48945182272`, `CodeQL` `48945182211`, `Agent standards
integrity` `48945182277`, dependency review `48945182401` and `Gitleaks`
`48945179907` SUCCESS on head `63f25eb`; merged as PR #191, squash `57f3c32`,
whose five `main` workflows (including `Publish HTML Kernel OS browser boot lab`
`48946528912`) all succeeded. **Not** claimed: a
native Linux run is not a QEMU boot, an HKEX image is not a CPL3 execution, a
kernel object is not a Limine ISO, and physical hardware remains NOT RUN; these
stay the existing QEMU and `build_boot.py` gates. The generated-C path itself is
unchanged; its `HK310_TOOLCHAIN` hint still claimed a C toolchain for
"native build/run", which after this PR was wrong and is corrected in the
section below.

## Issue #104 follow-up — the `HK310_TOOLCHAIN` hint now matches `--native` (merged PR #194)

PR #191 recorded one inconsistency in its own body: the generated-C toolchain
failure said *"Native build/run needs the x86-64 C toolchain"*, which after
`--native` existed reads as if the direct backend needed `gcc`/`ld`/`readelf`
too. The hint (a single `UsageError` hint string in `scripts/htmlk_report.py`,
which is what every failing `run`/`build` actually emits) now says that
**building or running without `--native`** goes
through generated C and needs the x86-64 C toolchain, that `--native` emits
machine code in this repository and needs no host toolchain, and that checking
or describing source never needs one. The diagnostic code, message, severity,
absent position, exit status and version-1 document shape are unchanged, no code
was added to the diagnostic catalog, and no generated-C behaviour changed — the
same missing `gcc` still fails closed with `ok: false` and no artifact.

`tests/test_htmlk_developer_cli.py::test_toolchain_hint_names_the_generated_c_path_and_the_native_escape`
fails `run` and `build --json` on an empty `PATH`, requires the hint to name the
generated-C path and `--native` (and not the old wording), requires the same
hint in the human `  hint:` line, and then runs `--native` on that same empty
`PATH` to prove the escape the hint names is real. Local: the new test passes;
`tests/test_htmlk_developer_cli.py` runs 25 tests with the same 7
generated-C/`gcc` failures as `main` `57f3c32` (that sandbox has no C
toolchain), `tests/test_htmlk_explain.py` 14 OK, `tests/test_htmlk_check_cli.py`
9 OK / 1 pre-existing `gcc` error. PR head `f6e1670` passed `Validate prototype`
`48948824198`, `CodeQL` `48948824165`, dependency review `48948824150`,
`Agent standards integrity` `48948824153` and `Gitleaks` `48948824429`; merged as
PR #194, squash `a69144f`. **Not** changed and **not** claimed: the separate
`htmlk explain HK310_TOOLCHAIN` catalog entry in `scripts/htmlk_explain.py` still
carries the older "building or running a native artifact" wording (`meaning` and
`fix`), because that file was outside that change's four allowed paths; it is a
two-line follow-up, not a behaviour difference — `explain` only describes the
code and never emits it.

## N2 Linux backend optimisation slices — N2.4–N2.9 and N2.15 (merged PRs #185, #189, #192, #197, #201, #217, #293)

Seven bounded, separately measured slices of the direct x86-64 **Linux** emitter
(`compiler/native_x86.py`) merged in that order, with N2.15 merged after the five
slices the next paragraph names; N2.7–N2.9 keep their own
evidence ledgers in [N2 backend §11–§13](../N2_NATIVE_BACKEND.md), and N2.8 is the
first slice that moves the measured time on the host it was measured on. None
touches the IR, the
ABI, the static work budget, the workflows or the site, and the Ring3 and kernel
emitters are not touched at all: every Ring3 `HKEX` and kernel object artifact
stays byte-identical — pinned image digests in the Ring3 and kernel suites, and
for N2.5/N2.6/N2.9 a test that disables the selection and compares the artifacts
(`test_ring3_and_kernel_artifacts_ignore_this_optimization`,
`test_ring3_and_kernel_emission_never_runs_these_passes`,
`test_ring3_and_kernel_never_run_the_new_passes`). Each slice has its own
regression tests — `tests/test_native_small_inline.py` for N2.4,
`tests/test_native_x86_n29.py` for N2.9, and the N2.5/N2.6 sections of
`tests/test_native_backend.py` — and the GCC differential suite runs
in CI. Each
PR head passed all five pull-request checks — N2.4 `Validate prototype`
`48924480180`, `CodeQL` `48924480222`, dependency review `48924480187`,
`Agent standards integrity` `48924480357`, `Gitleaks` `48924480587`; N2.5
`48940012202` / `48940011747` / `48940011722` / `48940011741` / `48940011832`;
N2.6 `48944696138` / `48944696151` / `48944696179` / `48944696147` /
`48944696495`.

N2.15 (PR #293) is recorded here as well, in the same shape, because it changed
the same emitter's emitted bytes; the five slices between it and N2.9 — N2.10 to
N2.14 — changed no row on this page and are recorded only in the
[N2 backend page](../N2_NATIVE_BACKEND.md) (§14–§18) and in
[PERFORMANCE.md](../PERFORMANCE.md).

- **N2.4 — bounded return-only function inlining (PR #185, squash `85a4722`,
  head `693e63c`).** A single-return function whose typed expression has at most
  12 scalar, non-faulting nodes (parameters, literals, conversions, unary and
  allowed binary arithmetic/bitwise/shift; no calls, arrays, division, loops or
  local declarations) is inlined at its call sites. Actual arguments are still
  evaluated exactly once in source order, so an unused argument that faults
  still faults; the ordinary function body stays emitted and every non-eligible
  call keeps the previous path. ABBA call workload (50,000 calls, CPU 2
  affinity, every checksum equal to an independent Python oracle):
  11.588/10.469 ms → 4.837/4.966 ms (−58.3% / −52.6%) while GCC stayed faster at
  3.05 ms; the function group grows 155 → 178 bytes and total Linux `.text`
  across the 32 accepted examples +1.1% (8 grow, 24 unchanged). That tradeoff is
  deliberate; it is not a speed claim.
- **N2.5 — register-resident top-level scalar locals (PR #189, squash `4501e0b`,
  head `c187d76`).** The first four outer-block scalar bindings (parameters and
  top-level `<let>`) with at least two statically expanded reads — each reference
  weighted by its statement's loop multiplier — are homed in `R12`–`R15`;
  everything else keeps its 8-byte slot, and arrays, nested declarations, loop
  indices and counters are never candidates, because with no live-range analysis
  this emitter never lets two bindings share a home. Linux `.text` 19,393 →
  19,066 bytes (−1.69%, none grew) and per-function memory operands `mix` 16→5,
  `branch` 12→5, `array` 22→19, `calls` 14→9. Only `branch` improved
  consistently (5.1%, 15/16 code placements); `mix`, `array` and `calls` stayed
  inside the ±1% placement noise, and a pilot had shown the *same* code moved by
  8 bytes varying 9.2%.
- **N2.6 — operand placement and fused compare-and-branch (PR #192, squash
  `9dff873`, head `969949a`).** Commutative leaf-first lowering and a comparison
  emitted straight into its `<if>`/`<while>` branch remove the operand spill
  pairs and the materialised boolean: `mix` 177→162 bytes / 48→39 instructions,
  `array` 192→182 / 51→45, `branch` 141→132 / 35→32, `calls` unchanged.
  `branch` 549.8→481.5 TSC ticks per call (−12%, 16/16 placements) and the
  others stayed within the reported 0.96–1.03 band; Linux `.text` 10,163 → 9,886
  bytes (−2.73%).
- **N2.7 — statically indexed array elements in registers, and adjacent
  store-to-load forwarding (PR #197, squash `c93432d`).** Every access to a
  qualifying array that is a proven literal index lets the hottest elements
  (weighted access count ≥ 2) live in the callee-saved homes scalar locals left
  free, and a reload that immediately follows its own store is dropped. `array`
  dropped from 19 to 3 frame-memory operands and `.text` 9,886 → 9,811 bytes
  (−0.76%), but **no workload moved** on this host (ratios 0.996–1.003, inside
  the placement noise of the two byte-identical control rows). [N2 §11](../N2_NATIVE_BACKEND.md).
- **N2.8 — constant folding and strength reduction of constant operands
  (PR #201, squash `26df711`).** A constant subtree becomes one `MOV`; `x + 0`,
  `x * 1`, `x / 1`, `x & (2**w−1)` and relatives emit no arithmetic; `x * 2**k`
  becomes `SHL`; `x * 3`/`5`/`9` become one `LEA`; a power-of-two divisor becomes
  `SHR`/`AND` (unsigned) or the bias-`SAR`/bias-mask-`SUB` sequence (signed), so
  no divisor test, fault call or `IDIV` is emitted for it; and a constant operand
  is applied as the instruction's immediate (a literal left of a commutative
  operator trades places first). Linux `.text` 9,811 → 9,403 bytes (−4.16%,
  8 images smaller, 15 byte-identical, none larger; `division-kernel.html`
  1,018 → 788) and all 25 Ring3/kernel artifacts stay byte-identical. Measured
  TSC ticks per call (200,000 calls, 16 placements, ABBA): `array`
  338.5 → 253.3 (0.746, 16/16) and `calls` 282.0 → 190.7 (0.671, 16/16),
  `branch` 489.1 → 473.5 (0.980, 14/16), `mix` unchanged (1.002, 6/16) and
  therefore the noise control. Division forms have no timing row — the
  repository harness refuses a function whose fixups reach the fault helpers.
  [N2 §12](../N2_NATIVE_BACKEND.md). PR head `032109a` passed `Validate prototype`
  `150952750550`, `CodeQL` `150952875721`, dependency review `150952642489`,
  `Agent standards integrity` `150952642481` and `Gitleaks` `150952633363`. At
  `26df711` four `main` workflows succeeded — `CodeQL` `49074909720`,
  `Gitleaks` `49074909722`, `Publish HTML Kernel OS browser boot lab`
  `49074909527` and `Agent standards integrity` `49074909718` — while `Validate
  prototype` `49074909716` was cancelled by the next push under the workflow
  concurrency group (a cancelled run is not a failure and not a pass); the next
  `main` head `7214746`, which contains #201, passed `Validate prototype`
  `49075416914`, `CodeQL` `49075416899`, `Gitleaks` `49075416984` and `Agent
  standards integrity` `49075416983`.
- **N2.9 — register-direct operands, register loop counters and a wide-literal
  pool (PR #217).** An operand that already lives in a register (a scalar home,
  a statically indexed element, or a pooled literal) is named by the ALU
  instruction instead of copied through `RCX`; a bounded loop keeps its counter
  in a callee-saved register (`CMP reg`/`INC reg` instead of
  `CMP [rbp-x]`/`ADD [rbp-x], 1`); a 64-bit literal no imm32 encodes and the
  program uses at least twice is loaded once in the prologue and named as the
  operand; `(x & mask) == 0` lowers to one `TEST r64, imm32`; `CMP r64, 0`
  becomes `TEST r64, r64`. This is the first N2.x slice measured with GCC, G++
  and Rust on the same host and in the same session (pyramid order over four
  compiler revisions, 21 trials per backend, 50,000 calls × 64 rounds, pinned
  CPU, every trial equal to an independent Python oracle): `mix` 11.457/11.614 →
  11.380/11.495 ms, `branch` 8.640/8.604 → 7.721/7.723 ms (−10.4%), `array`
  4.753/4.768 → 4.425/4.429 ms (−7.0%), `calls` 3.610/3.609 → 3.608/3.597 ms
  (no change outside the noise), against GCC 11.37–11.54 / 6.61–6.62 / 4.41–4.45
  / 3.50–3.53 ms in the same runs. Cumulative N2.0 → N2.9 on that host:
  `branch` −36.9%, `array` −64.5%, `calls` −62.8%, `mix` −0.2%. `mix` is exactly
  its own arithmetic chain (13 cycles per iteration) and every backend, GCC
  included, sits on that floor, so it carries no speed signal; `branch` remains
  1.17× GCC because GCC updates its loop-carried value in place while this
  emitter still copies it through `RAX` (there is no destination-directed
  lowering). 25 accepted Linux example images: `.text` 10,681 → 10,428 bytes
  (−2.37%), 18 smaller, 7 byte-identical, none larger; all 6 Ring3 `HKEX` images
  and 15 kernel objects byte-identical; 450 generated programs differentially
  matched the same emitter with all five passes off. [N2 §13](../N2_NATIVE_BACKEND.md),
  [runner and tables](../../benchmarks/compute/README.md),
  [raw report](../../benchmarks/compute/n29-20261213.json). PR head `e0efa34` passed
  `Validate prototype` `49090356881` (the `test` job, 10m23s), `CodeQL`
  `49090356915`, dependency review `49090356891`, `Agent standards integrity`
  `49090356931` and `Gitleaks` `49090355139`; squash merged as `7b52402`. That
  merge commit's own `main` push run `49091773046` was cancelled by the next
  merge under the workflow's `cancel-in-progress` group (a cancelled run is not
  a pass), so the first completed `main` run carrying the same gate,
  `49092545755` at `b3c4fd7`, is the main-branch PASS for this code.
- **N2.15 — frame layout by size class (PR #293, squash `c42a7db`, head
  `8bfdbbc`).** `_make_frame` keeps one block per binding and the same frame
  size and assigns the displacements smallest block first, so scalars, loop
  counters and small arrays take the one-byte `disp8` form and only the large
  array blocks keep `disp32`. Linux `.text` 15,050 → 14,247 bytes (−5.3 %, ten
  programs smaller, three unchanged), non-indexed `disp32` accesses 404/2,807 B
  → 142/961 B, and `monte-carlo-pi` grows 3 bytes (+0.2 %) because a hot two-word
  array was pushed below sixteen cold scalars — the limit the next slice (N2.16,
  §20) answers. 441 native tests (14 new), 857 generated programs differentially
  matched against the unchanged C backend, and all 51 compilable Ring3 `HKEX` and
  kernel images byte-identical. No speed change claimed. PR head `8bfdbbc`
  passed `Validate prototype` `50009590924` (the `test` job, 12m22s, 1,354 tests
  in 122.962s), CodeQL `50009590764`, `Gitleaks` `50009588430`, `Agent standards
  integrity` `50009590796` and dependency review `50009590899`. That commit's own
  `main` push `Validate prototype` `50012219149` was **cancelled** under the
  workflow's `cancel-in-progress` group while the same push's CodeQL
  `50012219101`, `Gitleaks` `50012219102`, `Agent standards integrity`
  `50012219150` and Pages `50012219171` succeeded; the next push (`2e9f97a`,
  merge of #294) then ran `Validate prototype` `50013421050` SUCCESS (the `test`
  job, 15m28s, 1,354 tests in 169.067s) on a main tree that contains `c42a7db`.
  Details: [N2 §19](../N2_NATIVE_BACKEND.md), [PERFORMANCE.md](../PERFORMANCE.md).

Honest shared limits: **N2.5–N2.8 were measured on a host with no C toolchain**,
so their GCC columns and `scripts/benchmark_compute.py` were **NOT RUN** there
(the GCC differential runs in CI); N2.9 was measured on a different host that
has one, so its rows are same-host, same-session comparisons against real GCC,
G++ and rustc. Across both, code placement, host load and frequency were not
fully controlled; there is no QEMU, kernel, Ring3, whole-program or
physical-hardware timing claim, these slices are not a register allocator, and
the measured gap to GCC is **not** closed (`branch` is still 1.17×). The measured
`mix` rows are at the function's own dependency-chain floor for every backend and
must not be read as a speed comparison. Raw reports and reproduction commands:
[N2 backend §9–13](../N2_NATIVE_BACKEND.md),
[N2.4 report](../../benchmarks/optimization/small-inline.md),
[differential suite](../../benchmarks/optimization/README.md),
[N2.9 compute tables](../../benchmarks/compute/README.md).

## M2-UX7-C2 — the browser-generated HKEX read back as a verified listing (merged PR #187)

C1 answered "the page can emit real machine code"; C2 answers what is inside it.
On `/live/`, an opt-in compile now also returns a bounded `layout` side table
recorded during the *same* emission pass (function ranges, text-payload ranges,
one span per emitted IR statement with its source line/column), and a closed
x86-64 decoder in `site/live/inspect.mjs` renders a per-instruction listing —
address, raw bytes, branch labels, source line and statement label, and an
`int 0x80` syscall name only when the immediately preceding instruction proves
the id. Each real `HK###_*` diagnostic becomes a source frame (line, column,
caret over tab-expanded text) with a button that puts the caret on that exact
position; a location the source does not have is refused instead of clamped. The
listing can be saved with a copyable offline reproduction command and the image
SHA-256. The decoder is read-only, bounded (≤4096-byte code page, ≤2048
instructions, ≤4096 spans, ≤400 rendered rows), renders with `textContent` only,
and fails closed on any form this generator cannot emit. PR head `4b9109f`
passed `Validate prototype` `48938381456`, `CodeQL` `48938381546`, dependency
review `48938381462`, `Agent standards integrity` `48938381523` and `Gitleaks`
`48938381584`.

Evidence (PR #187, squash `f789829`, head `4b9109f`): all 17 user-target examples
decode completely and every emitted byte is accounted for once; instruction
boundaries **and** mnemonics match GNU objdump 2.44 for **1,567** decoded
instructions; 12 negatives (unsupported `syscall`, doubled REX, truncated page,
span/branch off an instruction boundary, moved text range) are rejected; 7 new
Node-executed `BrowserMachineListingTests` plus the existing browser/backend/Pages
suites pass; the emitted bytes are unchanged, so every pinned image SHA-256 and
the offline `build_browser_hkex.py` output stay byte-identical. The panel was
then exercised in headless Chromium against a locally served `site/` with the
real published compiler files: the previously published 156-byte image
(`7089af04…`) decoded into 33 instructions with four named syscalls, the
downloaded `.hke` matched the offline build, and the diagnostic jump placed the
caret on the reported position. The differential decoder also caught two of its
own bugs before review (`setl`/`setle` and a missing `movabs` name). **Not**
claimed: a listing is a statement about **bytes, not execution** — the image
still cannot be loaded into the guest and the page cannot build an ISO (issue
#112 stage 3 stays open), there is no attestation for arbitrary images and no
sandbox claim, and this PR ran **no** QEMU boot or physical-hardware test
because no boot path changed.

## M5-E3-Q — a real CPL3 x87 error becomes an owned `#MF` (merged PR #188)

Two layers of one defect were measured in real BIOS QEMU before the fix. The
Limine handoff leaves `CR0.NE` clear, so an *unmasked* x87 error inside a loaded
Ring3 task was never reported at all — an unprivileged `SMSW` in the task
reported `CR0 = 0x11` (`PE|ET`), and a task that set its own control word and ran
`fldz; fdiv %st(0),%st(0); fwait` simply continued with a wrong NaN result. With
`CR0.NE` set, the same trusted program raised a genuine `#MF` (vector 16) that
destroyed the whole UART kernel (real BIOS QEMU exit 45, `M3_EXCEPTION V=10`,
`M3_ERROR=0x0`), with an intact **and** with a poisoned saved user RSP.

The loader now sets `CR0.NE|MP` for the app lifetime only, inside the existing
x87/FX ownership window, and restores the exact previous `CR0` on every common
return path with a read-back check (`M5_E3_USER_CR0_NOT_RESTORED` on mismatch); no
kernel FP arithmetic is added and kernel/handler code stays
`-mgeneral-regs-only`. A separate pure `htmlk_m5_bad_fpu_fault_vector()` (exactly
vector 16) and `htmlk_m5_bad_fpu_stack_owned()` reuse the exact 40-byte
`TSS.RSP0` frame and owner proof, published as their own entry points so the
strictly two-vector `#DE/#UD` contract is **not** widened; `#NM`, `#XM` and `#AC`
stay fail-stop, and supervisor or forged frames still `panic(16)`.

Evidence (PR #188, squash `2cb220e`, head `501f0d3`): each of 3 full
`qemu64,+x2apic` lifecycle boots interleaves 9 genuine task exits, 2 real x2APIC
timeouts, 9 genuine CPU faults (7 previous plus one intact-stack and one
poisoned-stack `#MF`) and 2 invalid syscalls, then a clean shell `exit`, with
exactly one `M5_E_USER_MF`, one `M5_E3_USER_MF_BAD_RSP_RETIRED`, per-fault
reclamation and no `M5_E3_USER_CR0_NOT_RESTORED`; the intact variant reports its
own `CR0` (`M5_C_USER_VALUE=51`, `PE|MP|NE|ET`) before faulting. No-timer E1 boots
retire both `#MF` variants, the legacy M5-C1 build still fails closed on the same
program (exit 45, `V=10`), and a host GCC UBSan `-O0`/`-O3` matrix proves the
vector-16 accept/reject set; PR head `501f0d3` passed `Validate prototype`
`48939031972`, `CodeQL` `48939031959`, dependency review `48939031968`,
`Agent standards integrity` `48939031965` and `Gitleaks` `48939031967`. **Not**
claimed: XSAVE/AVX state, concurrent or preemptively switched FPU contexts,
SMP, UEFI, a calibrated timer or physical hardware; a `#MF` outside the guarded
shell still fail-stops by design.

## M5-E3-S — an owned CPL3 control transfer outside the verified image (merged PR #193)

Every guard so far required the saved RIP to lie inside the verified image, but
that is a *content* property of the image, not an *ownership* property of the
task. Seven trusted ROMFS programs that branched outside their own image each
killed the whole UART kernel in real BIOS QEMU (exit 45, no prompt, no
reclamation): into the zero-filled tail of the own executable page (`#PF` error
`0x4`, `M3_RIP=0x40000000003B`), the same with `xorq %rsp,%rsp`, a non-canonical
address in that tail (`#GP` error `0x0`), a jump into the unmapped private half
(`#PF` error `0x14`, `RIP == CR2`), the present supervisor half (`#PF` error
`0x15`) and, on `-cpu qemu64,-nx`, `UD2` executed on the now-executable private
stack page.

Three new owner proofs (`htmlk_m5_offimage_noerr_owned`,
`htmlk_m5_offimage_gp_owned`, `htmlk_m5_offimage_pf_owned`) keep the same frame
and error-word positions, CPL3 selectors, live-owner, six-frame, active-CR3 and
trusted-return checks, add an out-of-image executable RIP (code-page tail, and
the private stack page only when the CPU cannot set NX) or a refused fetch
(`RIP == CR2`, error `0x14`/`0x15`), and **never inspect the saved user RSP**,
which may be valid or poisoned. They are tried only after the strict and
bad-user-RSP proofs of their vector reject, so no existing gate was widened, and
supervisor/forged frames plus legacy M5-C1 keep the original fail-stop.

Evidence (PR #193, squash `eceba9f`, head `cc42c64`): `scripts/test_m5_user_nx_stack.py`
(already in `Validate prototype`) asserts, per boot, 5 fault retirements, 5
six-frame reclamations, 5 healthy `/apps/hello.hke` re-runs, no `M3_EXCEPTION`
and a clean `M5_CONSOLE_EXIT`, over three x2APIC boots, plus a `-nx` no-timer
boot where the stack-resident `UD2` retires through
`M5_E3_USER_OFFIMAGE_EXEC_RETIRED`; the host `-O0`/`-O3` UBSan matrix enumerates
all 256 error values and rejects in-image RIPs, wrong offsets, wrong IST2 top,
kernel selectors, mismatched CR3 and five-frame states; all earlier E1/E3
recovery scripts and the legacy M5-C1 code-tail fail-stop (exit 45,
`M3_EXCEPTION V=0E`) still pass; PR head `cc42c64` passed `Validate prototype`
`48944932229`, `CodeQL` `48944932188`, dependency review `48944932238`,
`Agent standards integrity` `48944932193` and `Gitleaks` `48944932160`. **Not**
claimed: `#NM`, `#XM` (QEMU TCG never delivers it — investigated for this gate),
`#AC`, a non-executable guarantee on CPUs without NX, arbitrary/external ELF
authentication, SMP, UEFI, a calibrated timer or physical hardware.

## M5-E3-V — a poisoned Ring3 stack pointer's own page fault (2026-12-13)

M5-E3-H/J owned only the single guard page above the stack top, and M5-E3-S
never inspects user RSP, so the *rest* of the poisoned-stack `#PF` family was
still fatal: when the already-poisoned saved RSP itself forms the faulting
address, seven independently assembled trusted HKEX programs each destroyed the
whole UART kernel in real BIOS QEMU (exit 45, `M3_EXCEPTION V=0E`,
`M3_IST_PF_STACK_OK`, error `4` or `6`). `push`/`call` with `RSP=0` faulted at
`0xFFFFFFFFFFFFFFF8`, `pop`/`ret` at `0`, `mov 0x1000(%rsp),%rax` at `0x1000`,
and `RSP` at the code page base pushed at `BASE-8`. The same session measured
that the non-canonical form (`#GP` error 0), a poisoned-RSP `int $0x80` and the
guard-page write were already retired correctly.

A separate `htmlk_m5_bad_pf_poisoned_sp_owned()` gate keeps every existing
`#PF` proof (exact IST2 error word at top−48 and five-word frame at top−40, CPL3
selectors/RFLAGS, live selected app, six frames, private CR3, trusted kernel
return), the unchanged poisoned-RSP precondition and the in-image RIP, and owns
exactly the two not-present CPL3 data forms (`4`/`6`) with a CR2 outside both
mapped private pages — the address is otherwise diagnostic and never
dereferenced, as in the strict gate. Present forms `5`/`7` stay with
`htmlk_m5_bad_pf_stack_owned()`, `exception_idt.c` is unchanged, and no existing
gate was widened. New markers `M5_E3_USER_PF4_POISONED_SP_RETIRED` /
`M5_E3_USER_PF6_POISONED_SP_RETIRED`.

Evidence (local, this PR): `scripts/test_m5_user_bad_pf_stack.py` (already in
`Validate prototype`) reports owned `#PF4` in the no-timer boot, then two
complete `qemu64,+x2apic` boots with five poisoned-pointer programs
(`PF6×3`, `PF4×2`), six fault retirements, seven healthy HTML re-runs, one real
timeout, one ordinary `#PF5` fault and a clean `exit`, with no `M3_EXCEPTION`;
the legacy M5-C1 build of the new `push` program still exits 45 (`V=0E`), and
the existing M5-E3-H three-boot section is unchanged. The mixed lifecycle
stress now interleaves 10 genuine faults — 2 real timeouts, 2 invalid syscalls
and 10 healthy programs over three boots. Host GCC UBSan `-O0`/`-O3` admits
`CR2` values `0`, `0xFFFFFFFFFFFFFFF8`, `0x1000`, `BASE-8`, the guard page and a
supervisor address for errors 4/6 and rejects mapped-page `CR2`, a valid user
RSP, forged frame/error-word position, displaced IST2 top, CPL0 selectors,
wrong CR3, five frames, no active app, a retired task, an out-of-image RIP and
IOPL/TF/NT flags. Exact PR-head CI and the merge are recorded in the PR. **Not**
claimed: a general `#PF` fixup, nested-exception safety, `#AC`/`#NM`, FS/GS/FPU
or SMP context, arbitrary ELF authentication, UEFI or physical hardware.

## Home page rebuilt as a systems workbench sheet (merged PR #190)

`site/index.html` still read as a generated landing page and its claims had
drifted: the build was described as `HTML SOURCE → C / GCC → ELF / ISO → BOOT`
with no sign of the direct native emitters N2–N4, and the milestone strip said
`M2 / Partial` after the bounded M3 and M4 gates had passed. The home route is
now a workbench sheet: a bench header with a `target / language / verified / not
run` spec list and the two entry points, an evidence panel with the real
COM1/debugcon bytes of `examples/kernel.html` and the exit status
`scripts/test_boot.py` asserts, a build-path table (target × emitter × artifact ×
evidence) for the N4 kernel object, N3 Ring3 HKEX and N2 Linux ELF beside the
generated-C/GCC oracle they are differentially checked against, the real
generated `kernel_main` excerpt next to the source, an M0–M6 status table with
explicit verification limits, and grouped document paths that now include the
`NATIVE_BACKEND`/N2/N3/N4 pages. Every `PAGE 0N`/`FIG. 0N` badge, the stat strip,
the feature cards and the closing band are gone; below 700px a matrix row becomes
a stacked labelled record instead of a sideways-scrolling table.

Preserved and verified: every JavaScript hook and id, all eight boot choices with
`video` default, ISO/COM1 replay, and a masthead/footer that is byte-identical
across the three routes (a test compares them); site and script tests,
`agent_feature_map.py validate`, `roadmap.py --check` and `check_docs.py` pass;
desktop (1440px) and mobile (390px) render in headless Chromium in both themes
with no horizontal overflow; the stylesheet stamp moved to
`?v=20261212-workbench1` in all three pages and in `tests/test_site.py`. Merged as
PR #190, squash `eb91944`, head `01daf16`; PR-head CI `Validate prototype`
`48943105629`, `Agent standards integrity` `48943105628`, dependency review
`48943105625`, `CodeQL` `48943105649` and `Gitleaks` `48943105659` SUCCESS, and
the `main` push run that published Pages `48943982888` succeeded. **Not**
claimed: physical PC, UEFI, SMP or writable disks — and a visual preview is not
execution evidence; the deployed ISO boot in a browser remains the only web
evidence of native execution. See [website system](../WEBSITE_DESIGN.md).

## 2026-12-12 merge-commit CI note (why some push runs read `cancelled`)

Each of these PRs was squash-merged, and a push run on a merge commit is a
snapshot of `main` at that instant. Five of them (#187 `f789829`, #188
`2cb220e`, #192 `9dff873`, #193 `eceba9f`, #194 `a69144f`) had workflow runs
cancelled by the next push under the workflow concurrency group — `Validate
prototype` `48939323704`, `48940126339`, `48946234070`, `48946219285` and
`48949757311` (for `a69144f`), plus `Gitleaks` `48946219331` and `CodeQL`
`48946219375` for #193. At `a69144f` the other four workflows still succeeded
(`Gitleaks` `48949757253`, `CodeQL` `48949757292`, `Publish HTML Kernel OS
browser boot lab` `48949757298`, `Agent standards integrity` `48949757223`).
A cancelled run is not a failure and not a pass. The `main` head `57f3c32`,
which contains #185, #187, #188, #189, #190, #191, #192 and #193, passed all
five `main` workflows: `Validate prototype` `48946528868`, `CodeQL`
`48946528878`, `Gitleaks` `48946528835`, `Publish HTML Kernel OS browser boot
lab` `48946528912` and `Agent standards integrity` `48946528961`; and the head
`c93432d` (#194–#197 merged) passed all five again — `Validate prototype`
`48951380605`, `CodeQL` `48951380608`, `Gitleaks` `48951380602`, `Publish HTML
Kernel OS browser boot lab` `48951380607` and `Agent standards integrity`
`48951380601`.

## Issue #104 follow-up, second pass — `HK310_TOOLCHAIN` matches `--native` (merged PR #199)

PR #194 fixed the `HK310_TOOLCHAIN` hint that failing `run`/`build` commands
print, and recorded in its own section above that the separate
`htmlk explain HK310_TOOLCHAIN` catalog entry in `scripts/htmlk_explain.py`
still said *"building or running a native artifact"* needed the x86-64 C
toolchain. That entry is now corrected against the code: **without** `--native`,
`run` and `build` go through generated C, where a Linux executable needs `gcc`
and a Ring3 HKEX image also runs `ld`, `readelf` and `objcopy`; `--native`
encodes the same checked source as machine code in this repository, so `linux`
and `user` artifacts build and run with no host toolchain at all, and
`check`/`describe`/`fmt`/`explain` never need one; a `--native --target kernel`
object is also written with no toolchain, but the bootable ISO around it remains
a `scripts/build_boot.py` build that compiles `boot/` with `gcc` (driving `ld`),
inspects with `readelf` and packs with `xorriso`, so `HK310_TOOLCHAIN` can still
appear there.

The same sweep corrected the one other `--native` hint that had drifted:
`build --target kernel` without `--native` reported only "kernel artifacts must
be built as ISO using scripts/build_boot.py; never execute privileged kernels on
the host", which read as if `htmlk` could never produce a kernel artifact at all.
It now says generated C does not produce one, names `--native --target kernel`
for the object and `scripts/build_boot.py --kernel-native` for the ISO (which
regenerates the same object and links it), and carries that as an actionable
`hint:` line through the same version-1 document. The diagnostic code stays
`HK100_COMPILE`; no code was added to the catalog and no build behaviour changed.

Two gates keep the catalog honest. A `command` example may now record the hint
it really produces (`produces.hint`), and the verifier compares it with the live
diagnostic, so an explanation quotes the tool instead of paraphrasing it; and
the `HK310_TOOLCHAIN` fixed example is now the escape its hint names — the same
`PATH=/nonexistent` that produced the failure must run
`run hello.html --native` and print `42`. `tests/test_htmlk_developer_cli.py`
also checks the new kernel refusal message and hint, and that the `--native`
help of `check`, `build` and `run` states the no-toolchain fact and the
`build_boot.py` link step.

Local evidence (this sandbox has no C toolchain, so the generated-C tests fail
there exactly as on `main`): `tests.test_htmlk_explain` 17 tests OK (3 new);
`tests.test_htmlk_developer_cli` 26 tests with the same 7 generated-C/`gcc`
failures as `main` `0bf95b5` (25 tests, same 7); the seven `tests/test_htmlk*.py`
files in one run — 118 tests, 8 failures and 1 error, all `gcc`-dependent and
identical to `main` `0bf95b5` (114 tests, the same 9);
`python3 -m unittest discover -s scripts -p 'test_*.py'` 49 OK;
`agent_feature_map.py validate` 43 features; `check_docs.py` (23 documents,
8 demos) and `roadmap.py --check` pass.

PR head `0435634` passed `Validate prototype` `49072073270`, `CodeQL`
`49072073289`, dependency review `49072073271`, `Agent standards
integrity` `49072073277` and `Gitleaks` `49072073297`; merged as PR #199,
squash `a0821cf`, whose five `main` workflows also succeeded:
`Validate prototype` `49073249740`, `CodeQL` `49073249745`,
`Gitleaks` `49073249728`, `Publish HTML Kernel OS browser boot lab`
`49073249767` and `Agent standards integrity` `49073249748`, with no
cancelled run.

**Not** changed and **not** claimed: no grammar, IR, emitter, workflow, site or
`compiler/native_x86.py` change; the generated-C path, the
`scripts/htmlk_report.py` hint text, the `kernel` refusal's diagnostic code and
every artifact byte are unchanged. A native Linux run is still not a QEMU boot,
an HKEX image is not a CPL3 execution, and a kernel object is not a Limine ISO.

## PR #296–#310 — site discovery, Linux input/text/bytes, N2 I/O buffering, large arrays and bounded recursion (merged 2026-12-19/20)

Fifteen PRs merged after `d2d7f52` (#295). Every PR head passed all its run
checks: `Validate prototype`, CodeQL, Gitleaks, `Agent standards integrity`
and, where run, `Reject newly vulnerable dependencies`. Every merge commit's
own `push` validation also passed all five main workflows (`Validate
prototype`, CodeQL, Gitleaks, `Agent standards integrity`, `Publish HTML
Kernel OS browser boot lab`), **except** `9027ea4` (#305) and `47ccc8e`
(#307), whose `Validate prototype` and CodeQL push runs were `cancelled` by
the next merge under the workflow's `cancel-in-progress` group (merge push
runs `50510995399`/`50510995297` and `50514549311`/`50514549331`). The
following merges `2a61413` (#306) and `0a819e4` (#308) contain those changes
and passed all five workflows, and main head `160eb17` passed all five:
`Validate prototype` `50613840564`, CodeQL `50613840658`, Gitleaks
`50613840614`, `Agent standards integrity` `50613840602` and Pages
`50613840603`. A cancelled run is neither a failure nor a pass.

| PR | Squash merge | Landed |
| --- | --- | --- |
| #296 | `e79d14a` | Site crawler discovery: `site/sitemap.xml`, canonical page URLs and overview links in Home/Live/Boot Lab; `site/llms.txt` gained its static overview; `tests/test_site_discovery.py`. |
| #297 | `3ba1429` | Home/Live/Boot Lab intro now states what HTMLK is and is not (QEMU/browser demo kernel, not a daily OS, physical hardware untested) and shows the verified starter output `→ 42`; stylesheet cache token updated; `tests/test_site.py`. |
| #298 | `bc31b6a` | Linux `<input name type [arg]>` from stdin/argv; `<while>` without `max=` on Linux; Linux loop cap lifted to 2,147,483,647 and 20,000-step static work budget lifted on Linux only. Input failures share `HTMLK_INPUT_ERROR: EOF/MISSING_ARG/INVALID_TOKEN/OUT_OF_RANGE` and exit 67 between generated C and N2; kernel/Ring3 refuse `<input>` with `HK211_TARGET`. `examples/primes-input.html` (168 for 1000, 9592 for 100000), GBNF regenerated, docs/STATUS performance row aligned. |
| #299 | `148ec12` | Linux static output cap (16,384 bytes) lifted; `examples/primes-list.html`; `scripts/htmlk.py run` keeps its own 16 KiB result cap as harness protection; `tests/test_linux_unbounded_output.py`. |
| #300 | `ec232b7` | Linux fixed-length `bytes` buffer (`<let type="bytes" length="N">`, 1..65536 bytes, up to 16 buffers, byte read/store, `<print value="s" length="n"/>`); `examples/bytes-buffer.html`; target-parity and compiler/IR/native tests. |
| #301 | `dfd62ed` | Linux `<read into count mode="line\|word" [eof]>` (tag count 26→27), bytes literal store range check; `<read>`/input overflow exit 67 contract; `examples/read-line-words-upper.html` and `examples/read-lines-count.html`; GBNF and tests updated. |
| #302 | `95eefd6` | UTF-8 string literals for `bytes` buffers (Linux only); every `<print>` form now ends with a newline by default and `newline="false"` omits it on Linux/kernel (Ring3 refuses); `examples/korean-label.html`; `tests/test_string_literals.py`. |
| #303 | `061db81` | Optional `count="n"` on a bytes `text="..."` literal stores the encoded UTF-8 byte length in a pre-declared `u64` variable (`"합계: "` → 8, `""` → 0); GBNF and tests updated. |
| #304 | `f166284` | `describe()` now publishes a compiler-derived `capabilities()` block; `describe --brief` (text and `--json`) is rebuilt from those tables; new `scripts/build_llms_txt.py` generates `site/llms.txt` byte-for-byte; `tests/test_agent_docs_sync.py` pins the sync. |
| #305 | `9027ea4` | N2 Linux stdin/stdout buffered in two 64 KiB `.bss` buffers with flush before error exits and blocking reads, EINTR retry and no file-size growth; `tests/test_native_io_buffering.py`. Measured whole-program results are in [PERFORMANCE.md](../PERFORMANCE.md) (`wordcount` 22 MiB `0.840×`, `fizzbuzz` 1M `0.643×` GCC). |
| #306 | `2a61413` | `<elseif>`/`<elif>` accepted inside its `<if>` body as a branch clause like `<else>`; sibling form preserved; mixing forms is `HK108_CHAIN`; `tests/test_elseif_inside_if.py`. |
| #307 | `47ccc8e` | Docs/diagnostics sync for the inner `<elseif>` form: `describe()` note, `HK108_CHAIN` hint/explain, `docs/M2_BRANCH_CHAINS.md`, `docs/NATIVE_BACKEND.md` N2 Linux notes and regenerated `site/llms.txt`. |
| #308 | `0a819e4` | Linux `bytes` buffers passed by reference to functions (`params="buf:bytes"`), capacity travelling with the buffer and runtime bounds checks; `examples/bytes-ref-param.html`; `tests/test_bytes_ref_params.py`. |
| #309 | `4428a77` | Linux top-level numeric arrays up to 65,536 elements and 64 declarations in static `.bss` (above 64 elements; file size unchanged); numeric array reference parameters `a:u64[]`; `examples/sort-input.html` (N=50,000); kernel/Ring3 keep 64 elements/16 declarations and refuse array reference parameters with `HK211_TARGET`. |
| #310 | `160eb17` | Linux bounded direct and mutual recursion on `<function>` with optional `max_depth="N"`, default `min(16384, 4194304 // frame_size)` inside the shared 4 MiB stack budget; overflow flushes stdout, writes `HTMLK_STACK_OVERFLOW` to stderr and exits 68 identically in generated C and N2; kernel/Ring3 refuse recursive cycles and `max_depth=` with `HK211_TARGET`; `examples/recursion-fib.html`; `tests/test_recursion.py`. |

Whole-program measurements at `160eb17` (AMD EPYC 9R14 shared guest, GCC 11.2.1
`-O2 -static`, CPU 2 pinned, median of 21/15/11 alternating trials) are now in
[PERFORMANCE.md](../PERFORMANCE.md): `sort-input` 50k `1.710×` GCC, `recursion-fib`
`1.889×`, `primes-input` 1M `1.031×`, `wordcount` 22 MiB `0.840×`, `fizzbuzz`
1M `0.643×`, `bytes-upper-loop` `2.605×`. They are whole-process latencies on
one shared host, not a language ranking or steady-state CPU throughput claim.

The follow-up docs-sync PR raised the public grammar JSON bound from 16 KiB
(16,191 of 16,384 bytes used) to 32 KiB (current description 17,067 bytes
with the recursion guidance included), added the Linux recursion/`max_depth`/
exit 68 guidance to `describe --brief` and `site/llms.txt`, corrected the Home
page's old "recursion refused" line (now Linux-only bounded recursion; kernel,
Ring3 and browser refuse), and re-ran the generated docs/grammar checks.

## PR #311–#314 — grammar cap 32 KiB, C/N2 differential fixes, N2 optimizations, `void` functions and signed indexes (merged 2026-12-20)

Four PRs merged after `160eb17` (#310). Every PR head passed all its run
checks: `Validate prototype` (`test` job runs `50634870673` for #311,
`50636027172` for #312, `50639154172` for #313, `50645063575` for #314),
CodeQL, Gitleaks, `Agent standards integrity` and dependency review. Every
merge commit's own `push` validation passed all five main workflows
(`Validate prototype`, CodeQL, Gitleaks, `Agent standards integrity`, `Publish
HTML Kernel OS browser boot lab`), **except** `10443a0` (#311), whose
`Validate prototype` push run `50636752262` was `cancelled` by the next merge
under the workflow's `cancel-in-progress` group (its CodeQL `50636752276`,
Gitleaks `50636752271`, `Agent standards integrity` `50636752199` and Pages
`50636752306` passed). The next merge `a4fa043` (#312) contains #311 and
passed all five workflows, and main head `2466ce0` (#314) passed all five:
`Validate prototype` `50646649325`, CodeQL `50646649276`, Gitleaks
`50646649242`, `Agent standards integrity` `50646649247` and Pages
`50646649301`. A cancelled run is neither a failure nor a pass.

| PR | Squash merge | Landed |
| --- | --- | --- |
| #311 | `10443a0` | Docs sync described in the section above: public grammar JSON cap 16 KiB → 32 KiB, `describe --brief` Linux recursion guidance, regenerated `site/llms.txt`, Home page recursion wording corrected to Linux bounded recursion, this `STATUS.md` #296–#310 table and `docs/PERFORMANCE.md` 2026-12-20 measurements. |
| #312 | `a4fa043` | C/N2 differential fixes: recursion stack budget shared per recursion group (functions that can be active on one stack share the group's largest `frame_size`; the three-function chain now exits 68 with `HTMLK_STACK_OVERFLOW` instead of SIGSEGV), complete `frame_size` accounting (struct-return call scratch block, 8-byte return slot, `<for>` index plus counter 16 bytes), defined left-to-right evaluation order in generated C when an expression calls a function with a `bytes`/numeric-array reference parameter (sequenced temporaries; short-circuit preserved), `fflush(stdout)` before `<input>`/`<read>`, leading-zero decimal literals for `max_depth`, array `length` and bytes `length`, the short implicit `<program>` entry gets the Linux large-array allowance, and N2 exits 1 on a failed stdout write like generated C. Frame/budget analysis moved to `compiler/numeric_types.py` and is re-exported by `language.py` (`language.py` 129,460 B, `numeric_types.py` 13,031 B, under the 131,072 B cap). Tests: `tests/test_recursion.py`, `tests/test_large_arrays_ref.py`, `tests/test_bytes_ref_params.py`, `tests/test_native_io_buffering.py`; docs `docs/M2_SYNTAX_BOUNDARY.md`, `docs/TARGET_PARITY.md`, `docs/M2_LANGUAGE_CONTRACT.md`. |
| #313 | `e51597d` | N2 Linux optimization only (no C or front-end change; every Ring3 HKEX and kernel object byte-identical): recursion depth in reserved `R14` (`INC R14; CMP; JBE` / `DEC R14`), branchless single conditional increment (`<if>` with literal `k` in 1/2/4/8), multiply-high constant unsigned `/` and `%` for non-power-of-two divisors plus reciprocal-of-10 `print_u64`, call-free scalar array-ref view cache; `tests/test_native_perf_n2.py` (18 tests). PR-body measurements on the author host (AMD EPYC 9R45, 31 interleaved trials, GCC `-O2 -static` oracle): `sort-input` 50k 0.613× baseline, `bytes-upper-loop` 0.652×, `fizzbuzz` 1M 0.647×; these figures were not added to `docs/PERFORMANCE.md`. |
| #314 | `2466ce0` | Linux developer-experience features: `returns="void"` functions (no final `<return>`, and a `<return>` inside is refused) and the one call-statement spelling `<call value="fn(a, b)"/>` (`CallStmtIR`, `Type.VOID`; a scalar return may also be discarded, a struct-returning call is refused with a `<let>` hint; implemented in generated C, direct x86-64 and `site/live/x86.mjs`); `i32`/`i64` array, struct-array and `bytes` indexes (a literal out-of-range index remains a compile-time error; a negative or `>= length` signed runtime value exits 66 with `HTMLK_ARRAY_BOUNDS` identically in C and N2); Linux functions accept up to 6 parameters (`rdi, rsi, rdx, rcx, r8, r9`; kernel and Ring3 keep 4; rejection messages `exceed limit of 6` / `of 4`); `examples/quicksort-input.html` (sorted 20,000 input reaches the bounded default recursion depth and exits 68 identically in C and N2; random input sorts identically); `examples/sort-input.html` and `examples/bytes-ref-param.html` use `<call>` with unchanged output; `compiler/diagnostics.py` capabilities (`functions`, `indexes`), the generated GBNF and `docs/M2_SYNTAX_BOUNDARY.md` updated; `compiler/language.py` 130,853 B (cap 131,072); `tests/test_dx_features.py` (22 C/N2 differential tests). |

PR #314 head validation: `python3 -m unittest discover -s tests` 1613 tests
(1603 passed, 9 skipped, 1 environment-only error,
`test_independent_gnu_linker_exact_bytes`, because this container's musl
binutils emits `.note.gnu.property`); `python3 scripts/test_native_linux.py`
**ALL NATIVE PROOFS PASS** (all examples including `quicksort-input.html`,
C vs N2 differential); `python3 scripts/test_native_fuzz.py` PASS (857
compared cases); `node scripts/test_live_grammar.mjs`,
`test_browser_compiler.mjs`, `test_browser_hkex.mjs`, `test_live_editor.mjs`
and `test_live_boot_journal.mjs` pass; `scripts/build_htmlk_gbnf.py --check`,
`scripts/build_llms_txt.py --check`, `scripts/agent_feature_map.py validate`,
`scripts/check_docs.py` and `scripts/roadmap.py --check` pass. The PR container
lacked `make`/QEMU, so the kernel/Ring3 QEMU scripts were not run locally
there (their unit-level artifact/golden checks in
`tests/test_native_backend.py` passed); the merged tree's `Validate prototype`
CI run passed the QEMU/ISO suite. Limitations recorded by #314 at that
revision: a `returns="void"` function had no bare early return (added in #318
below), a struct-returning call cannot be discarded with `<call>` (bind it with
`<let>`), and `examples/quicksort-input.html` intentionally exits 68 on sorted
20,000 input under the default recursion depth.

## PR #315–#316 — docs sync for #311–#314 and `value_types.py` split (merged 2026-12-20)

Two PRs merged after `2466ce0` (#314). PR #315 head `145441f6` passed
`Validate prototype` `50653513226` (`test` job SUCCESS), CodeQL `50653513193`,
Gitleaks `50653513219`, `Agent standards integrity` `50653513211` and
dependency review `50653513199`. PR #316 head `e553d01f` passed `Validate
prototype` `50653959153` (`test` job SUCCESS), CodeQL `50653959158`, Gitleaks
`50653959257`, `Agent standards integrity` `50653959136` and dependency
review `50653959150`. Merge `7bb038d` (#315) had its push `Validate
prototype` `50655468491` and CodeQL `50655468414` **cancelled** by the next
merge under the workflow's `cancel-in-progress` group; its Gitleaks
`50655468421`, `Agent standards integrity` `50655468455` and Pages
`50655468481` passed. Merge `a7954ca` (#316) contains #315; its push runs
Gitleaks `50655519245`, `Agent standards integrity` `50655519217`, CodeQL
`50655519213` and Pages `50655519319` succeeded, as did `Validate prototype`
`50655519203` (`test` job SUCCESS); all five main workflows passed on
`a7954ca`, which contains #315. A cancelled run is neither a failure nor a pass.

| PR | Squash merge | Landed |
| --- | --- | --- |
| #315 | `7bb038d` | Docs/site sync for PR #311–#314: `docs/STATUS.md` records the #311–#314 table, squash SHAs, PR-head/merged-main CI and validation evidence; `docs/TARGET_PARITY.md`, `docs/NATIVE_BACKEND.md`, `docs/N2_NATIVE_BACKEND.md`, `docs/M2_LANGUAGE_CONTRACT.md`, `docs/M2_SWITCH_STRUCTS.md` and `site/index.html` describe `returns="void"` with `<call value="..."/>`, Linux functions with up to six parameters (kernel/Ring3 keep four) and signed `i32`/`i64` array, struct-array and `bytes` indexes (negative or `>= length` runtime index exits 66 with `HTMLK_ARRAY_BOUNDS`); `scripts/build_llms_txt.py` renders the functions and indexes capabilities from `describe()`, `site/llms.txt` is regenerated and `tests/test_agent_docs_sync.py` pins the derived text. |
| #316 | `a7954ca` | `compiler/value_types.py` (23,744 B) is split out of `compiler/language.py`: self-contained array/bytes/struct type helpers, bytes text literal decoding, `<read>` and `count=` target validation, variable-free integer literal folding and `<set>` target parsing, re-exported unchanged by `language.py`. `language.py` drops from 130,853 B (219 B headroom under the 131,072 B per-file browser-compiler cap) to 110,942 B (20,130 B headroom). `value_types.py` is published in the browser compiler bundle (`scripts/build_public_browser_compiler.py` and the Worker `FILES` list, now **eight** modules), mapped in `CODEMAP.md` and `agent-evals/feature-contracts.json`, and `docs/M2_BROWSER_COMPILER_C.md` plus `tests/test_public_browser_compiler.py` were updated to the eight-module count. No behavior, diagnostics, AST/IR output or public exports change. |

This docs PR fixes the one remaining stale "seven canonical Python compiler
modules" phrase in the M2-UX7-A section above (now eight, including
`value_types.py`) and records the fresh 2026-12-21 whole-program measurements
at `a7954ca` in [PERFORMANCE.md](../PERFORMANCE.md) (`quicksort-input` 20k
1.166× / 50k 1.245× GCC, `sort-input` 50k 0.929×, `recursion-fib` 1.114×,
`bytes-upper-loop` 1.618×; whole-process medians on one shared host, not a
language ranking).

## PR #317–#319 — fresh benchmarks, void early `<return/>`, Linux `<halt code>`, `<print stream="stderr">` and `<read arg="k">` (merged 2026-12-20)

Three PRs merged after `7bb038d` (#315) / `a7954ca` (#316). Every PR head
passed all its run checks: `Validate prototype` (`test` job runs
`50657115892` for #317 docs-only, where `test` was skipped and the
markdown-only documentation validation passed; `50657968167` for #318;
`50661718899` for #319), CodeQL, Gitleaks, `Agent standards integrity`,
dependency review and `Change scope (fail open)`. Every merge commit's own
`push` validation passed all its triggered main workflows
(`Validate prototype`, CodeQL, Gitleaks, `Agent standards integrity`, and
`Publish HTML Kernel OS browser boot lab` where the site path filter applied):
`4ee7f42` (#317) ran `Validate prototype` `50657300898`, CodeQL `50657300782`,
Gitleaks `50657300881` and `Agent standards integrity` `50657300814` (its Pages
workflow did not run because #317 changed only `docs/PERFORMANCE.md` and
`docs/STATUS.md`); `af9a5b6` (#318) ran `Validate prototype` `50659796974`,
CodeQL `50659797031`, Gitleaks `50659797033`, `Agent standards integrity`
`50659797075` and Pages `50659797076`; `c9e4a46` (#319) ran `Validate
prototype` `50663381041`, CodeQL `50663381098`, Gitleaks `50663381043`,
`Agent standards integrity` `50663381122` and Pages `50663381071`. All are
SUCCESS. A skipped job is not a pass.

| PR | Squash merge | Landed |
| --- | --- | --- |
| #317 | `4ee7f42` | Fresh same-host whole-program benchmarks at `a7954ca` in [PERFORMANCE.md](../PERFORMANCE.md) (`quicksort-input` 20k 1.166×, 50k 1.245× GCC; `bytes-ref-param`; re-measured Linux examples) and the STATUS #315–#316 sync recorded in the section above, fixing the stale "seven canonical Python compiler modules" line to eight. Docs only: no compiler, site, `site/llms.txt` or workflow change. |
| #318 | `af9a5b6` | DX Wave 2 Linux/void features, byte-identical between generated C, N2 and (for void early return) browser `site/live/x86.mjs`: `returns="void"` functions accept a bare early `<return/>` (no `value=`), while `<return value="..."/>` in a void function and a bare `<return/>` in a value-returning function are refused with `HK202_TYPE`; Linux `<halt code="N"/>` (decimal literal 0..255, leading zeros allowed) flushes buffered stdout and exits with N (exit 1 if that stdout write fails), kernel refuses `code=` with `HK211_TARGET`, existing Ring3 `code=` unchanged; Linux-only `<print stream="stdout\|stderr">` (default `"stdout"`) on text, numeric and raw bytes prints flushes stdout before writing stderr so interleaved bytes match, kernel/Ring3 refuse `stream="stderr"` with `HK211_TARGET`, unknown values are `HK102_ATTRS`; N2 fix so an array passed by reference keeps its frame block instead of register element homes. Capabilities (`print.stream*`, `halt_code`, `functions.void_return_statement`), brief, hint catalog, GBNF, `site/llms.txt`, `docs/M2_LANGUAGE_CONTRACT.md`, `docs/M2_SYNTAX_BOUNDARY.md`, `docs/N2_NATIVE_BACKEND.md`, `docs/TARGET_PARITY.md` updated; `tests/test_dx_wave2.py` added; `compiler/language.py` 111,790 B. `docs/STATUS.md` and `docs/PERFORMANCE.md` were not touched. |
| #319 | `c9e4a46` | Linux `<read into="buf" count="n" arg="k"/>`: copies the raw bytes of `argv[k]` (same 1-based positive decimal literal 1..2147483647 as `<input arg="k"/>`, no trailing NUL) into a local `bytes` buffer or `bytes` reference parameter; `into=` and `count=` stay required and `arg=` cannot be combined with `mode=`/`eof=`. Missing `argv[k]` flushes stdout, writes `HTMLK_INPUT_ERROR: MISSING_ARG` to stderr and exits 67; an argument longer than the buffer capacity writes `HTMLK_INPUT_ERROR: OUT_OF_RANGE` and exits 67; an empty argument stores `count=0` and leaves the buffer untouched. Generated C (`htmlk_read_arg`, `main(argc, argv)`) and N2 (`read_arg` helper with the saved entry stack pointer in `R15`) are byte-identical on stdout, stderr and exit code; kernel and Ring3 still refuse `<read>` with `HK211_TARGET`. `examples/read-arg-upper.html`, `tests/test_read_arg.py` (18 tests), GBNF, `site/llms.txt`, diagnostics/brief notes, `docs/M2_SYNTAX_BOUNDARY.md` and `docs/TARGET_PARITY.md` updated; `compiler/language.py` 113,241 B. |

Validation evidence from the PR bodies (all local host tests, not a QEMU or
physical-hardware claim): PR #318 ran `python3 scripts/test_native_linux.py`
(**ALL NATIVE PROOFS PASS**, 41 examples including `html-u64-report.html` now
executed on Linux with exit 7 differential and the kernel halt-code refusal),
`scripts/test_native_fuzz.py` (857 compared cases PASS), `scripts/test_linux.py`
(LINUX PASS), the affected `tests/` suites including `dx_wave2`,
`target_parity`, `compiler_semantics`, `htmlk_explain`, `browser_hkex_backend`
and `agent_docs_sync`, `python3 -m unittest discover -s scripts -p 'test_*.py'`,
the GBNF/llms/public-grammar/public-browser-compiler and docs/standards checks,
the Node live tests and a GCC `-Werror` kernel C compile. PR #319 ran
`python3 -m unittest tests.test_read_arg -v` (18 tests with N2 and GCC
differential OK), 202 tests across the related suites (1 skipped),
`python3 scripts/test_native_linux.py` PASS (including `read-arg-upper.html`),
`scripts/test_native_fuzz.py` 857 cases PASS, `build_htmlk_gbnf.py --check`
`HTMLK_GBNF_OK 3882edea…`, `build_llms_txt.py --check` OK (7,391 bytes), the
public browser compiler (8 files) and public grammar (19,939 bytes < 32,768),
the Node grammar/browser-compiler tests, `unittest discover -s scripts` (79
OK), and the full `tests` discovery (1,645 tests with only the already-known
environment-bound host-wrapper/readelf/ASan failures; none touched the
change). Both are Linux-only changes: QEMU/BIOS boot and physical hardware are
unaffected by the feature itself and were carried by CI's native/QEMU jobs, not
re-run locally for this sync.

This docs PR syncs the remaining prose and agent-facing pins with #317–#319:
corrects the #314 "no bare early return" limitation, records #317–#319 above,
updates `docs/NATIVE_BACKEND.md`, `docs/N2_NATIVE_BACKEND.md`,
`docs/M2_LANGUAGE_CONTRACT.md` and `site/index.html` for void early `<return/>`,
Linux `<halt code>`, `<print stream="stderr">` and `<read arg="k"/>`, and extends
`tests/test_agent_docs_sync.py` to pin the derived halt-code, print-stream,
read-arg and void-return capabilities. `site/llms.txt` is already generated
from `describe()` by `scripts/build_llms_txt.py` and `--check` is clean; no
compiler, IR, native backend, site JS or workflow file changes.

## PR #320–#322 — Linux `<input ok="flag">`, the Linux text stdlib and the #317–#319 docs sync (merged 2026-12-22)

Three PRs merged after `c9e4a46` (#319). PR #320 is the docs-only sync recorded
above; #321 and #322 are Linux-only userspace features. Every PR head passed
all its run checks: `Validate prototype` PR-head test jobs `50844928427` (#320,
`test` pass in 12m51s, `Markdown-only documentation validation` skipped),
`50849723459` (#322, `test` pass in 14m16s, markdown-only validation skipped)
and `50849387861` (#321, `test` pass in 18m0s, markdown-only validation
skipped), with `Change scope (fail open)` passing on all three; CodeQL
(`50844928512` for #320, `50849723412` for #322, `50849387707` for #321: all
four Analyze jobs and CodeQL pass), Gitleaks (`50844928436`, `50849723543`,
`50849388603`), `Agent standards integrity` (`50844928407`, `50849723464`,
`50849387761`) and dependency review (`50844928460`, `50849723458`,
`50849387858`) all passed. Merge-commit `push` runs: `4f94f99` (#320) ran
`Validate prototype` `50847630740`, CodeQL `50847631065`, Gitleaks
`50847630895`, `Agent standards integrity` `50847630984` and Pages
`50847631001`, all SUCCESS. `eaa33c0` (#322) ran CodeQL `50852660014`,
Gitleaks `50852659976`, `Agent standards integrity` `50852660055` and Pages
`50852659870` SUCCESS; its `Validate prototype` `50852660012` was cancelled
under the workflow's `cancel-in-progress` group when #321 merged next, so the
merged-main `Validate prototype` evidence for this tree is run `50853083597`
on `6aa8c67` (SUCCESS, including the `test` job; on `6aa8c67`, CodeQL
`50853083548`, Gitleaks `50853083700`, `Agent standards integrity`
`50853083626` and Pages `50853083800` all SUCCESS). A cancelled job is not a
pass.

| PR | Squash merge | Landed |
| --- | --- | --- |
| #320 | `4f94f99` | Docs-only sync of #317–#319 (section above): `docs/STATUS.md` record, `docs/NATIVE_BACKEND.md`, `docs/N2_NATIVE_BACKEND.md`, `docs/M2_LANGUAGE_CONTRACT.md`, `site/index.html` M2 row for void early `<return/>`, Linux `<halt code>`, `<print stream="stderr">` and `<read arg="k"/>`, and `tests/test_agent_docs_sync.py` pins for the derived capabilities. `site/llms.txt` was already generated (7,391 bytes); no compiler, IR, native backend, site JS or workflow change. |
| #321 | `6aa8c67` | Linux `<input name="x" type="u32\|u64\|i32\|i64\|bool" [arg="k"] ok="flag"/>`: `ok="flag"` names a pre-declared `bool` variable. A valid token stores the parsed value and sets `flag=true`; `EOF`, `MISSING_ARG`, `INVALID_TOKEN` and `OUT_OF_RANGE` store 0 (`false` for `bool`), set `flag=false`, write no stderr, do not exit 67 and continue. Without `ok=` the exit-67 `HTMLK_INPUT_ERROR` contract is unchanged. An undeclared, non-`bool` or non-plain `ok=` target is refused with `HK202_TYPE` like `<read eof="...">`; kernel and Ring3 refuse `<input>` with `HK211_TARGET`. Generated C (`htmlk_input_fail` plus an `ok` pointer on `htmlk_input_finish`/`htmlk_input_number_stdin`/`htmlk_input_number_arg`) and the direct x86-64 backend (`input_stdin`/`input_arg` return the success bit in `RDX`, stored into the flag's frame slot or register home) are byte-identical on stdout, stderr and exit code. GBNF metadata (`at-input-ok`), `site/llms.txt`, `docs/M2_SYNTAX_BOUNDARY.md` and `docs/TARGET_PARITY.md` updated; `examples/input-ok-flag.html` added; `tests/test_input_ok.py` adds 21 tests, with `tests/test_compiler_semantics.py`, `tests/test_agent_docs_sync.py` and `tests/test_typed_ir.py` updated; `compiler/language.py` 113,722 bytes. |
| #322 | `eaa33c0` | `examples/stdlib/text.html`: Linux `bytes`-slice text helper module exporting `bytes_eq` (six parameters, two reference slices, `u64` offset-wrap refusal), `find_byte`, `find_last_byte` (signed `i64` indexes), `count_byte`, `is_ascii_digit`, `is_ascii_space`, `to_upper_inplace` (void, bare early `<return/>`) and `parse_u64` (strict decimal with `u64` overflow check into an `out:u64[]` slot); loops are bounded at 65537 so a length above the caller's capacity reaches the runtime bounds check (exit 66 `HTMLK_ARRAY_BOUNDS`). `examples/stdlib/text-app.html` is the runnable stdin driver; `tests/test_stdlib_text.py` (11 tests) checks the module fragment and its Linux-only refusal, compares every export and the demo against an independent Python oracle, and requires byte-identical stdout/stderr/exit status between the direct x86-64 backend and host-gcc generated C. No compiler, IR, native backend, site or workflow change. |

Validation evidence from the PR bodies (local host tests, not QEMU or
physical-hardware claims): #320 ran `build_llms_txt.py --check` (7,391 bytes),
`build_htmlk_gbnf.py --check`, `check_docs.py`, `agent_feature_map.py
validate` (48 features), `roadmap.py --check` and `tests.test_agent_docs_sync
tests.test_site tests.test_site_discovery` (29 tests OK; Node-dependent tests
skipped because `node` is not installed in that container). #321 ran
`tests.test_input_ok` (21 tests with host gcc), the full `tests` discovery
(1,666 tests with only the pre-existing environment-limited failures), the
related suites, `scripts/test_native_linux.py` (ALL NATIVE PROOFS PASS
including `input-ok-flag.html`), `scripts/test_linux.py` (P2 LINUX USERSPACE
PROOF PASS), `build_htmlk_gbnf.py --check`, `build_llms_txt.py --check`,
`agent_feature_map.py validate`, `roadmap.py --check`, `check_docs.py` and
`.agents/check_standards.py` (`compiler/language.py` 113,722 bytes, 13.24%
under the browser compiler cap). #322 ran `tests.test_stdlib_text` (11 tests,
native only and with bundled gcc 11.2.1 native + generated-C parity),
`check_docs.py`, `agent_feature_map.py validate` (48 features),
`roadmap.py --check`, `htmlk.py fmt --check`/`check` on both new files and
`scripts/test_native_linux.py` (46 PASS entries); `tests.test_htmlk_bundle`
fails in that container only because `readelf` is missing (`HK310_TOOLCHAIN`).
The Browser target is N/A for the text stdlib (bytes reference parameters and
the 65536 loop bound are Linux-only), and no QEMU or physical-hardware run
applies to these Linux userspace changes.

This docs PR syncs the remaining diagnostics and prose with #320–#322:
`compiler/diagnostics.py` gains a dedicated `HK202_TYPE` hint for `<input>
ok=` errors (the declared `bool` flag recipe, the non-fatal success/failure
values and the Linux-only scope, matching the `<read eof="...">` hint), and
its `<input>` attribute hint and `describe()` note now list `ok=`;
`site/index.html` names Linux `<input … ok="flag"/>` and the
`examples/stdlib/text.html` helpers; `tests/test_input_ok.py` pins the new
hint. `site/llms.txt` is already generated from the compiler and `--check` is
clean. No `compiler/language.py`, `compiler/native_x86.py`, IR, native
backend, site JS or workflow file changes.

## PR #323–#326 — the `<input ok="flag">` docs sync, Linux array helpers, `bits64` helpers and N2 loop-byte optimizations (merged 2026-12-22)

Four PRs merged after `6aa8c67` (#321): #323 is the docs-only sync recorded
above, #324 and #326 are Linux-only standard-library modules and #325 is a
Linux-only N2 emitter slice. Every PR head passed all its run checks: `Validate
prototype` PR-head test jobs `50854138351` (#324, head `76e8c51`), `50859137481`
(#326, head `8913718`) and `50860254186` (#325, head `558f2f3`), with CodeQL
(`50854138263` / `50859137288` / `50860254201`), Gitleaks (`50854138399` /
`50859137710` / `50860249559`), `Agent standards integrity` (`50854138345` /
`50859137457` / `50860254222`) and dependency review (`50854138236` /
`50859137276` / `50860254639`) all passing. An earlier #325 head `b3485bc`
failed `Validate prototype` `50859134480` and was superseded by `558f2f3`.
Merge-commit `push` runs: `bcb87cc` (#324) ran `Validate prototype`
`50857717568`, CodeQL `50857717604`, Gitleaks `50857717584`, `Agent standards
integrity` `50857717580` and Pages `50857718182`, all SUCCESS. `81b27c0` (#323)
ran CodeQL `50860825683`, Gitleaks `50860826091`, `Agent standards integrity`
`50860825817` and Pages `50860825762` SUCCESS; its `Validate prototype`
`50860825781` was cancelled under the workflow's `cancel-in-progress` group.
`de20269` (#326) ran CodeQL `50862992456`, Gitleaks `50862991841`, `Agent
standards integrity` `50862991794` and Pages `50862992467` SUCCESS; its
`Validate prototype` `50862992440` was cancelled. `acb4d36` (#325) ran
`Validate prototype` `50863734329`, CodeQL `50863734369`, Gitleaks
`50863734377`, `Agent standards integrity` `50863734441` and Pages
`50863734382`, all SUCCESS; the scheduled CodeQL run `51310181732` on
2026-12-23 also passed. A cancelled job is not a pass.

| PR | Squash merge | Landed |
| --- | --- | --- |
| #323 | `81b27c0` | Docs-only sync of #320–#322 (section above): the `HK202_TYPE` hint for `<input ok="flag">`, `docs/STATUS.md` record, the `site/index.html` M2 row naming Linux `<input … ok="flag"/>` and the `examples/stdlib/text.html` helpers, and `tests/test_input_ok.py` pins. No compiler, IR, native backend, site JS or workflow change. |
| #324 | `bcb87cc` | `examples/stdlib/array.html`: Linux array helpers over array slices (`a:u64[]`, `a:i64[]` reference parameters) — `sum_u64` (wrapping sum), `min_i64`/`max_i64` (0 for an empty slice), `is_sorted_u64` (non-decreasing precondition), `reverse_u64_inplace` (void, bare early `<return/>`), `binary_search_u64` (lowest index or -1, overflow-free midpoint `lo + (hi - lo) / 2`) and `lower_bound_u64` (first index >= target or len). Loops are bounded at 65537 so a length above the caller's capacity reaches the runtime bounds check (exit 66, `HTMLK_ARRAY_BOUNDS`). `examples/stdlib/array-app.html` is the runnable stdin driver; `tests/test_stdlib_array.py` (13 tests) compares every export and the demo with an independent Python oracle and requires byte-identical stdout/stderr/exit status between the direct x86-64 backend and host-gcc generated C. |
| #326 | `de20269` | `examples/stdlib/bits64.html`: pure scalar `u64`/`bool` bit helpers on every target — `is_pow2_u64`, `popcount_u64` (Kernighan's loop), `ctz_u64`/`clz_u64` (64 for 0), `rotl_u64`/`rotr_u64` (`r % 64`, identity on multiples of 64, no shift by 64) and `next_pow2_u64` (0 → 1, above 2^63 overflows to 0). It is a separate module because `bits.html` is at the Ring3 code-page cap (`prime-flags.html` uses 4038 of 4064 bytes). `examples/stdlib/bits64-app.html` is the stdin driver; `tests/test_stdlib_bits.py` (14 tests) checks every export and the demo against an independent Python oracle and N2/C parity. |
| #325 | `acb4d36` | Linux-only N2 optimizations inside the `_optimize_operands` gate (Ring3 and kernel artifacts byte-identical): block-local count-up `<while>` counters homed in scalar registers, `RBX` added to the non-call-free scalar pool, direct `CMP reg, imm32` for a register home, pooled magic reciprocal constants in loops, homed-index bytes load/store addressing without the RAX copy, `SUB byte [addr], imm8` for the proved-safe same-array `text[i] = text[i] - imm` shape, rotated unbounded `<while>` loops, and the magic-remainder dividend parked in a scratch register. Benchmarks (taskset -c 2, 21 trials x 3 passes, median): `bytes-upper-loop` 8.401 → 5.138 ms (−38.8%, ratio to HTMLK-C 1.806× → 1.104×) and `quicksort-input` (50k) 7.338 → 6.843 ms (−6.7%, 1.303× → 1.215×). Verification: 506 native tests, `scripts/test_native_linux.py` ALL NATIVE PROOFS PASS, `scripts/test_native_fuzz.py` 1200 cases (857 compared, all matched C), Ring3 (28) and kernel (23) example artifacts 0-byte diff. |

Validation evidence from the PR bodies (local host tests, not QEMU or
physical-hardware claims): #324 ran `tests.test_stdlib_array` (13 tests),
`htmlk.py fmt --check` on both new files, `check_docs.py`,
`agent_feature_map.py validate` (48 features) and the related stdlib suites;
host-gcc parity ran on the PR CI. #326 ran `tests.test_stdlib_bits` (14 tests,
N2 + host-gcc via the bundled toolchain), `tests.test_stdlib` (23 passed, 1
skipped), `tests.test_htmlk_fmt` and `tests.test_modules` (69 passed). #325 ran
`unittest discover -s tests -p 'test_native*.py'` (506 tests OK, 7 skipped),
`scripts/test_native_linux.py`, `scripts/test_native_fuzz.py`, the `scripts`
discovery (79 tests OK), `check_docs.py` and `agent_feature_map.py validate`,
and added focused tests in `tests/test_native_perf_n2.py`. This sync also adds
the N2.17 section to `docs/PERFORMANCE.md` (the PR's two measured workloads and
its correctness evidence, with the accumulator-copy item left open). The Browser
target is N/A for the Linux-only stdlib modules and N2 slice; no QEMU or
physical-hardware run applies to these Linux userspace changes.

---

**Post-snapshot addendum (2026-12-25):** the two sections below were carried
over verbatim from PR #332 (`docs/STATUS.md`, +53 lines) into this archive in
the documentation-reorganization PR #331, so the evidence for PR #328–#330 is
not lost while `docs/STATUS.md` stays short. They are not part of the
`c416230` snapshot above; no wording or evidence was edited.


## PR #328–#329 — the `sort_u64_inplace` stdlib helper and N2.18 leaf `<let>` homes (merged 2026-12-24)

Two PRs merged after `6dbeb55` (#327): #328 is a Linux-only standard-library
addition and #329 is a Linux-only N2 emitter slice. Every PR-head check passed:
`Validate prototype` PR-head runs `51530657290` (#328, head `cd2ec64`) and
`51537702015` (#329, head `d15ce92`), with CodeQL (`51530656502` /
`51537702072`), `Agent standards integrity` (`51530656493` / `51537702152`),
Gitleaks (`51530652104` / `51537698316`) and dependency review
(`51530656586` / `51537702187`) all SUCCESS. Both PRs merged with every check
complete and no failing check (11 passed, 0 failing on each PR page).

| PR | Squash merge | Landed |
| --- | --- | --- |
| #328 | `0d02f7b` | `examples/stdlib/array.html`: `sort_u64_inplace(a:u64[], len:u64)` — in-place ascending insertion sort over a `u64` slice, `max="65537"` loops so a length above the caller's capacity reaches the runtime bounds check (exit 66, `HTMLK_ARRAY_BOUNDS`), short-circuit inner guard so no negative index is formed, early bare `<return/>` for `len < 2`, elements at index `len..` untouched. After it runs `is_sorted_u64` is true and the two search helpers' precondition holds. New `SortTests` in `tests/test_stdlib_array.py` (empty/one/two, duplicates, reverse, already sorted, 2^63 / 2^64−1, tail preservation, bounds exit 66, export list, generated-C signature), compared with an independent Python oracle and byte-for-byte between N2 and host-gcc generated C. `docs/LANGUAGE_HUMAN_AGENT.md` stdlib export list names `sort_u64_inplace`. |
| #329 | `fe21c24` | Linux-only N2.18 inside the `_optimize_operands` gate (Ring3 and kernel artifacts byte-identical): a scalar `<let>` whose value is a scalar local (`VarIR`) or a statically proven array element (`ArrayLoadIR` with a literal index) loads once straight into its register home, dropping the `MOV dst, RAX` copy and the `MOV RAX, src` reload. Literals, field reads and converted initialisers (`ConvertIR`) keep the general path; the forwarded-load fact is cleared because RAX no longer holds the result. Fixed compute kernels (`benchmark_compute.function_bytes` + objdump, 11 workloads): 288 → 279 instructions, 987 → 960 bytes (−2.7 %); `phases` 73 → 66 / 257 → 236, `loop-constants` 22 → 21 / 75 → 72, `invariant-prefix` 21 → 20 / 66 → 63. New `LeafLetHomeTests` in `tests/test_native_perf_n2.py`; `docs/N2_NATIVE_BACKEND.md` §22 and `docs/PERFORMANCE.md` record the rule, exactness argument and size table. |

Validation evidence from the PR bodies (local host tests, not QEMU or
physical-hardware claims): #328 ran `tests.test_stdlib_array` (17 tests OK),
`htmlk.py fmt --check examples/stdlib/array.html`, `check_docs.py`,
`agent_feature_map.py validate` (48 features), `roadmap.py --check` and
`tests.test_agent_docs_sync tests.test_stdlib_text` (26 tests OK). #329 ran
`unittest discover -s tests -p 'test_native*.py'` (511 tests OK, 1 skipped),
`scripts/test_native_linux.py` (ALL NATIVE PROOFS PASS),
`scripts/test_native_fuzz.py` (every compared program matched the C backend),
`check_docs.py`, `agent_feature_map.py validate` and `roadmap.py --check`. No
timing claim is made for #329 (the change is inside the ±1 % noise on the
measuring host); only instruction and byte counts are claimed. The Browser
target is N/A for both; no QEMU or physical-hardware run applies to these Linux
userspace changes. No IR, ABI, budget, workflow or site JS change.

## PR #330 — the `xmas-sort-app.html` example (merged 2026-12-24)

One example file after `fe21c24` (#329): `examples/stdlib/xmas-sort-app.html`,
an input-free demo beside `array-app.html` that prints a 12-value sack, sorts
it with `sort_u64_inplace`, prints it again and checks `is_sorted_u64`. It sits
in `examples/stdlib/` because `<import path="./array.html"/>` resolves within
that directory. Merged as squash commit `c416230` (`feat(examples): add an
xmas-sort demo using sort_u64_inplace (#330)`), 27 additions, 1 file. Two
follow-up commits on the PR branch fixed editor-inserted indentation before the
merge (`7037766`, `926ca39`), after which `htmlk.py fmt --check` was clean.
PR-head checks on `926ca39`: `Validate prototype` run `51581067873`, CodeQL
`51581067594`, `Agent standards integrity` `51581067663`, Gitleaks
`51581063928` and dependency review `51581067589`, all SUCCESS; 11 passed, 0
failing on the PR page. Local validation: `htmlk.py fmt --check
examples/stdlib/xmas-sort-app.html`, `htmlk.py run ... --native` and the C path
(the same output), `tests.test_agent_docs_sync tests.test_typed_ir
tests.test_htmlk_fmt tests.test_site` (72 tests OK), `tests.test_typed_ir
tests.test_htmlk_fmt tests.test_htmlk_grammar tests.test_modules
tests.test_stdlib_array` (128 tests OK, 1 skipped), `check_docs.py` and
`agent_feature_map.py validate` (48 features). No compiler, IR, test, site,
workflow or other doc change; no QEMU or physical-hardware run applies.
