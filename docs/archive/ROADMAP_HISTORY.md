> **ARCHIVED SNAPSHOT — not current truth.** This file preserves the full text of `docs/ROADMAP.md` as it stood on `main` at `c416230` (2026-12-25), before the documentation reorganization PR. Relative links were rebased for this `docs/archive/` location; wording, PR numbers, SHAs, CI run IDs, byte counts and limitations are unchanged. Current document: [../ROADMAP.md](../ROADMAP.md). Archive index: [README.md](README.md).

# HTML Kernel OS — development roadmap / 개발 로드맵

**Audience:** human contributors, beginner programmers, coding agents, reviewers.
**Project goal:** express increasingly capable **native OS/kernel logic** in an HTML-like systems language, while retaining a reproducible boot chain and honest execution evidence.

> **한국어 요약:** `kernel.html → C → x86-64 커널 이미지 → 실제 QEMU BIOS 부팅`이 로컬 및 GitHub CI에서 검증됐어(M1). M2의 핵심 변수·타입·제어 흐름·함수·배열을 QEMU에서 검증했고, **M3의 제한된 메모리·예외 처리 QEMU 완료 기준도 통과했어.** **M4의 제한된 단일 CPU Ring3 선점·오류 격리까지 실제 QEMU에서 입증**했고, 현재 목표는 **M5 사용자 환경의 오류·타임아웃·수명주기 안전성 검증**이야. M6 실기기 검증은 아직 별도 단계로 남아 있어. 실제 커널 부팅은 첫 성취로 검증됐고, **브라우저 체험도 한 Chromium 환경에서 동작을 확인**했어. Linux 사용자 프로그램의 최초 실행 경로는 구현·CI 검증됐고, 실제 PC 부팅은 추후 목표야. 브라우저 UI 시뮬레이션은 커널 부팅 증거가 아니야. 구체적인 병행 계획은 [IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md)를 참고해.

## How to read this / 읽는 방법

- **Milestone ID `M0`…`M6`** is stable: use it in Issues, PRs, commits, checkpoints, and agent reports.
- **Acceptance gate** is the only definition of completion. A document, stub, generated object, or passing unit test alone cannot satisfy a boot/hardware gate.
- **Dependencies** are prerequisites, not permission to claim they passed. Implementation can be explored in parallel on separate branches; completing a later milestone still requires its prerequisites.
- **Current truth** lives in [STATUS.md](../STATUS.md), actual source/tests, and GitHub CI. The roadmap describes goals and requirements; it is **not** an implementation scoreboard.
- Work on the **nearest unmet, unblocked milestone**, except for a confirmed high-priority correctness/security/privacy issue. Separate exploratory design from verified implementation.
- Each task needs a measurable outcome, a negative test/failure case, and explicit NOT RUN evidence classes. See [VALIDATION.md](../VALIDATION.md).

## Founder interview Q1–Q20 and parallel delivery plan

The completed [founder interview](../INTERVIEW_DECISIONS.md) confirms **D + E** success criteria: prove actual source-derived kernel boot first, then expand real HTML-language kernel functions and practical use; adjust later gates only with observed evidence. The [implementation plan](../IMPLEMENTATION_PLAN.md) maps work into **P0–P5 execution slices**: language-core reliability, M1 boot, minimal Linux userspace target, language usability, browser/Windows demos, and existing M3–M6 kernel capabilities. **P-slices are planning workstreams, not replacement M-milestones or shipped features.**

M1 QEMU BIOS boot and one Chromium browser boot are verified; the M2 **core boot-integrated programming subset is verified** (see STATUS), with M3 and bounded M4 QEMU acceptance already evidenced (see STATUS). M5 is the **current suggested milestone**, focused on strengthening the real UART/ROMFS/loaded-user runtime after its narrow command→file→execution proof; Linux-native compilation is now verified for the existing language subset; Linux OS/distribution support remains a separate, unimplemented goal. Continue developing reusable compiler semantics and target-specific execution support. Any website/browser UI simulation must be labeled separately from real boot emulation.

## Current milestone selection (2026-11-23 verified snapshot)

- **M0–M3:** bounded, documented native QEMU acceptance proofs completed; not a general-purpose compiler/kernel maturity certification.
- **M4:** single-vCPU native QEMU task preemption, CPL3 page/stack separation and real offender-fault survival completed through merged PRs #65, #68 and #69. No SMP, arbitrary process API or production-grade task isolation claim.
- **M5 — current NEXT:** bounded ROMFS, real COM1 console and standalone CPL3 program execution merged (#62, #66, #70, #72); guarded user fault and invalid syscall recovery merged (#77/#78); real non-yielding task x2APIC timeout merged (#79). **M5-E3** mixed-lifecycle QEMU stress merged as PR #80 (`b1bac26`) after real QEMU CI/Gitleaks PASS; more independent fault-injection/security review remains before broader M5 maturity can be called complete.
- **M6:** read-only-first real hardware acceptance remains **NOT RUN**; do not infer physical device compatibility from BIOS QEMU or browser v86 boot.

The marker `— NEXT` is a **planning recommendation**, not an authoritative completion flag; current truth is code/PR/CI and [STATUS.md](../STATUS.md). Reconcile it on new merges rather than leaving agents on historical workstreams.

## Milestone overview

| ID | Goal | Depends on | Acceptance gate / 완료 기준 |
| --- | --- | --- | --- |
| **M0** | HTML → freestanding native object | — | Parser tests + generated C + x86-64 object from the same source (baseline achieved; see STATUS) |
| **M1** | **Boot HTML-derived code in QEMU** | M0 | Reproducible x86-64 boot image; headless QEMU emits exact expected message from `kernel.html`; bounded automated PASS and negative FAIL |
| **M2** | Readable core programming language | M0; M1 for OS-integrated gate (design work can start earlier) | Variables, types, arithmetic, branches, loops, functions + safe diagnostics; representative source examples compile and run in the boot environment |
| **M3** | Memory and fault handling | M1, relevant M2 primitives | Memory map, bounded physical allocator and virtual mapping, deliberate fault evidence, repeatable QEMU tests |
| **M4** | Scheduling and privilege separation | M3 | Two distinct tasks execute deterministically; user/kernel isolation and bad-access rejection are demonstrable |
| **M5 — NEXT** | Minimal useful operating environment | M4 | Console input, small read-only initial filesystem, independent user program execution and reproducible tests |
| **M6** | Reliability + carefully scoped real-hardware trial | M5 | Recoverable, read-only-first physical test on an explicitly supported machine with reproducible observations; no untested hardware-wide support claim |

### M0 — source-to-object baseline (already evidenced)

- The **original M0 baseline** supported `<kernel>`, `<onboot>`, `<print>`, `<halt/>` only and sent output to **QEMU debugcon port 0xE9**. Subsequent M2 source-language, COM1 and framebuffer development must not be mistaken for that original narrow feature set.
- Acceptance: parse valid input; reject invalid structures; compile freestanding C with `-Werror`; verify the object format.
- **Does not prove:** bootloader linkage, QEMU execution, actual physical I/O, an OS, or general Python-level language features.
- References: [CODEMAP](../../CODEMAP.md), [STATUS](../STATUS.md).

### M1 — first *real* boot (verified; see STATUS/CI)

1. Choose/pin a verified **Limine** version and boot protocol; document artifact provenance and build prerequisites.
2. Define the correct kernel entry/linker layout; reuse the **HTML-generated `kernel_main`** and a minimal auditable handoff shim if required.
3. Build a bootable image in CI, not just an ELF relocatable object. Invoke headless QEMU with explicit machine options and `-debugcon` capture.
4. Confirm the **message originates from compiled `examples/kernel.html`**, not a hard-coded bootloader banner or test fixture.
5. Add deterministic timeout/halt outcome; test wrong/missing output and boot failure so a silent hang cannot pass.
6. Record exact commands, artifact SHA, log excerpt, source revision and CI link in STATUS/PR.

**Gate:** QEMU produces the expected message and a bounded automated test passes for an exact committed image.
**Not included:** RAM management, disk driver, real PC boot, graphical desktop, or hardware compatibility.
**Failure risks:** Limine protocol version mismatch, wrong memory mapping/link addresses, host-toolchain assumptions, debugcon incorrectly interpreted as screen output.

### M2 — easy-to-read but systems-capable language

**M2-UX1 human/agent development interface (merged PR #103):** a read-only `scripts/htmlk_check.py` calls the existing typed compiler for kernel/Linux/Ring3 validation, returns caret/line/column/hints for beginners or stable version-1 JSON diagnostics and a table-derived `--describe --json` grammar for agents. A **single real** HTML source [`examples/human-agent-hello.html`](../../examples/human-agent-hello.html) passes all three targets; Linux native execution and 2× real QEMU Ring3 execution plus changed-source/changed-ISO/changed-CPU-output proofs PASS locally. Exact PR-head CI/Gitleaks passed and merged, while an external user study remains pending. The next proposed UX slices cover editor integration, safe modules and measured ease rather than new parallel parsers. [Human + agent language interface](../LANGUAGE_HUMAN_AGENT.md).


**Partial implementation:** u32/u64 arithmetic, scoped typed functions, if/else and bounded repeat are CI-verified with QEMU/Linux and a Chromium browser boot. Signed i32/i64, explicit width/signedness conversions, unsigned bitwise/shifts and repeat break/continue have **real Linux + QEMU, PR/main CI and Chromium browser boot PASS** (PR #29). Independent 464-case Python-vs-GCC (-O0/-O3 UBSan) arithmetic differential test passes locally. See [M2_LANGUAGE_CONTRACT.md](../M2_LANGUAGE_CONTRACT.md). Bounded condition-driven `while` and integer division/remainder are merged (#35/#36); checked local arrays and five representative native learner tasks are merged and CI-verified (PR #37, main run `45092578504`). The M2 core gate is met for its **documented supported subset**, with real QEMU/Linux positive and negative tests. This is **not** the full general-purpose language goal. Static file modules compose a program from function fragments (M2-UX19 below); value structs with field reads and writes are merged (M2 value structs row in STATUS) and M2-UX21 below adds `<switch>` and struct parameters/arrays. Struct pointers and references, versioned modules and namespaces, heap allocation, memory-safe low-level APIs, external novice evaluation and comparative performance measurements remain OPEN; M2-UX23 (below) adds struct returns and whole-struct copies on the generated-C path.

1. Write a versioned [language design](../LANGUAGE_DESIGN.md): grammar, nesting, attributes, names, expressions, whitespace, entities, Unicode, errors, versioning.
2. Implement a typed AST/semantic validation (no silent HTML browser error-recovery); accept/reject fixtures before native codegen.
3. Implement a minimal **documented** set of variables/constants, integer types, arithmetic, boolean conditions, bounded loops and functions; distinguish `safe` and explicit `unsafe` operations.
4. Add actionable errors with filename, line/column, invalid construct and suggestion.
5. Validate five beginner exercises, error paths and kernel/boot integration using the M1 harness.
6. Compare readability with Python based on real examples; do **not** claim "Python-level ease" without measured user tasks.
7. Set up fair, correctness-checked **C++/Rust native baseline comparisons** once representative CPU/memory constructs run; see [PERFORMANCE.md](../PERFORMANCE.md). Do not claim speed parity from a generated object or QEMU boot alone.

**Gate:** every supported construct has a formal example, diagnostics, positive/negative tests and observed native execution through the M1 image.
**Not included:** pretending the language is standard HTML, automatic pointer safety without a proof, full Python compatibility, unplanned dynamic runtime/GC.

**M2-UX19 static file modules (Issue #104):** `<import path="./lib/math.html"/>` resolves before parsing, so `compiler/modules.py` composes one canonical document from function-fragment modules and the unchanged front end parses it exactly once. Paths are relative, `.html`, confined to the program's directory, never absolute or through a symlink; each module expands once in document order, nesting is bounded to 4 levels and 16 files, cycles report their chain, and duplicate function names are rejected rather than shadowed. Generated C and native code are byte-identical to the same program written in one file, diagnostics name the module file and its own line, and `htmlk check/build/run --native`/`fmt` work on module files while an in-memory source with no path is refused. Qualified names, versioning, visibility, conditional imports and separate compilation remain OPEN. [M2-UX19](../LANGUAGE_HUMAN_AGENT.md#m2-ux19-static-file-modules-import-issue-104), [example](../../examples/modules/app.html).

**M2-UX2 one-command native language workflows (merged PR #106):** a small real typed-compiler frontend `scripts/htmlk.py` offers `check`, `describe`, actual Linux native ELF `run`, and `build` to ELF/HKEX with JSON for agents; no new grammar. An independent QEMU test uncovered the existing prebuilt-image vs HTML syscall ABI difference; source-attested `--user-app-html-proof` now recompiles the supplied source and byte-verifies HKEX before selecting HTML-only full-u64/multi-report ABI. Three native guest modes validate honest original and changed HTML output plus unproved legacy fail-stop for incompatible syscalls. Negative proof/image/symlink and output-overwrite controls are required. **Local and exact-head PR QEMU CI/Gitleaks PASS, merged; no secure arbitrary code runner or measured Python-level ease.** [M2 native developer CLI](../LANGUAGE_HUMAN_AGENT.md).

**M2-UX3 application source naming (merged PR #107):** add outer `<program><main>…</main></program>` syntax **for Linux and Ring3 only**, keeping legacy `<kernel><onboot>` and exact source-generated C semantics unchanged; reject privilege escalation by refusing the alias on the kernel target. Real native GCC Linux execution, actual QEMU twice-running the new user HTML, modified source→different ISO/CPU values, source pair/attribute/type errors have local proof; exact PR-head QEMU CI/Gitleaks PASS and merged as PR #107. Discoverable grammar metadata now contains 18 documented tags, still one typed AST/parser. See [human/agent app syntax](../LANGUAGE_HUMAN_AGENT.md).

**M2-UX4 GitHub Pages source authoring (merged PR #108):** a browser-only editor can download the exact edited UTF-8 HTML bytes (0 < bytes ≤ 4096), give beginners the real local compiler command, and reuse the existing imported ISO/ROMFS native CPU run path. Actual Chromium 390px verified byte-exact modified source file and size boundaries; real QEMU built the exported JS template into a native ISO, read matching ROMFS source, executed Ring3 `2026`, and changed HTML `2031` generated distinct ISO/CPU output. No JS fake execution or promise that static Pages compiles edited HTML. PR #108 exact-head CI/Gitleaks PASS and merged; actual public Pages HTML editor and true browser CPU source-mutation round-trip verified. Arbitrary-image sandbox and measured usability remain open. [Web source editor](../M2_WEB_EDITOR.md).

**M2-UX5 compiler-backed language server (merged PR #109):** standard bounded JSON-RPC LSP stdio adapter reuses the canonical typed compiler for real target errors, Unicode-safe UTF-16 source ranges, grammar-derived tag/attr completion, hover and agent `htmlk.describe`. Separate subprocess protocol tests, malformed frames, stale document ordering and Linux/user/kernel target switching PASS locally. PR #109 exact-head CI/Gitleaks PASS and merged. Packaged IDE extension and beginner usability studies remain open. [LSP contract](../M2_LANGUAGE_LSP.md).

**M2-UX6 publicly discoverable grammar (merged PR #111):** publish a small JSON reference generated **directly from the existing typed Python compiler's tables** and show a searchable read-only tag/attribute/parent guide beside the GitHub Pages source editor for humans and agents. The alias-aware parent list accurately exposes `<program><main>` without a second parser, and native Linux/Ring3 codegen remains identical. Deterministic Python generator, Node/browser metadata validators and site artifact assertions are added; PR #111 exact-head CI/Gitleaks PASS, merged, and public Pages verified: 18 actual tags, searchable attributes and real guest boot. Usability study remains unperformed. [Shared browser/agent grammar](../M2_PUBLIC_LANGUAGE_GRAMMAR.md).

**M2-UX7-A real browser HTMLK→C (PR #114 merged, public Chromium verified):** a fresh on-demand Pyodide 0.29.5 Worker executes the exact six canonical Python compiler modules, publishes versioned source-file SHA-256, generates real x86-target C, shows the original compiler's typed error hints and allows downloading C text. Real Chromium and local CPython produced identical generated-C SHA-256 for source 2026 (`9c27437b…`) and changed source 2031 (`8a28a5d…`), and rejected `<prnit>` with real line 5/column 5 `HK101_TAG`. Bounded 4KiB HTML, 128KiB C, 90s Worker, stale output rejection. **A genuine browser-native executable HKEX/ISO and changed real browser CPU output from *this browser compiler* are NOT IMPLEMENTED**; original local native builder remains the accepted path. External pinned CDN runtime trust/privacy and mobile performance still require study. [Proof](../M2_BROWSER_COMPILER_C.md), [remaining build stages Issue #112](https://github.com/Eun-si123/html-kernel-os/issues/112).

**M2-UX7-B1 native TinyCC x86-64 backend (local experimental branch; PR CI/merge pending):** a second opt-in backend compiles canonical typed HTMLK C with minimal freestanding headers, safely adapts compiler-created string constants to `.rodata`, rejects unsupported/absolute relocations, non-RX writable allocated sections and oversize code, and packages the actual linked x86 .text into existing 32-byte-header HKEX. Boot builder requires the exact HTML source to regenerate **byte-identical TCC HKEX** before permitting HTML-specific syscalls, and mandatory guarded x2APIC timeout. Local real QEMU boots passed **six** sources (text, mixed repeated reports, full unsigned u64, custom function, checked array/while/wide division, 2026→2031 changed app) with six-frame reclamation and refused source/ABI mismatch. **Native Linux TCC experiment only: no TinyCC WebAssembly port, no browser x86/ISO builder, no native browser-generated guest run.** [Evidence](../M2_TCC_NATIVE_PROOF.md), [Issue #112](https://github.com/Eun-si123/html-kernel-os/issues/112).

**M2-UX7-C1 real browser x86-64 HKEX generation (stage 2 of #112):** the Pages Worker now lowers the canonical typed IR (`compiler.ir` exported by `scripts/ir_export.py`) to genuine x86-64 machine code with a repository-owned encoder (`site/live/x86.mjs`) and packages it in the existing HKEX container, alongside the unchanged real C output. No second parser and no fabricated guest output; unknown IR, oversized text/frames/code fail closed. Local: 300 randomised typed programs matched an independent semantics model on executed machine code, five fixtures ran instruction-by-instruction under the kernel's exact page layout, pinned image hashes are unit-tested. Native: `scripts/build_boot.py --user-app-js-proof` rebuilds the snapshot byte-exactly before producing an ISO, and `scripts/test_browser_hkex_qemu.py` boots real `qemu64,+x2apic` guests comparing browser and GCC images of one source. **Not implemented: browser ISO build, loading the new image into the guest, arbitrary-image attestation, sandbox claims and low-RAM measurement.** [Evidence](../M2_BROWSER_HKEX.md), [Issue #112](https://github.com/Eun-si123/html-kernel-os/issues/112).

**M2-UX7-C2 read the generated bytes back (merged PR #187, `f789829`):** the same Worker now returns a bounded layout side table recorded during the emission pass, and a closed x86-64 decoder (`site/live/inspect.mjs`) renders a per-instruction listing whose boundaries **and** mnemonics match GNU objdump for 1,567 instructions across all 17 examples; each real diagnostic becomes a source frame with a jump-to-position button. The image bytes are unchanged and no guest output is printed: a decoded listing is evidence about bytes, **not** that a CPU ran them, and loading the image into the guest is still #112 stage 3. [Listing and limits](../M2_BROWSER_HKEX.md).

**N2 Linux backend optimisation slices N2.4/N2.5/N2.6 (merged PRs #185, #189, #192):** on top of the direct x86-64 Linux emitter, bounded return-only inlining (11.6/10.5 ms → 4.8/5.0 ms on the call workload for +1.1% total `.text`), register-resident outer-block scalars (Linux `.text` −1.69%, one branch-heavy workload 5.1% faster) and operand placement with a fused compare-and-branch (`branch` −12%) were merged, each with its own regression section and each leaving every Ring3 and kernel artifact byte-identical. These are measured, bounded slices of a Linux target — not a register allocator, and the gap to GCC is not closed; no QEMU, whole-program or physical-hardware performance claim exists. [N2 backend §9–10](../N2_NATIVE_BACKEND.md), measured detail in [STATUS](../STATUS.md).

**Public Pages presentation — home page as a systems workbench sheet (merged PR #190, `eb91944`, head `01daf16`):** the site system's home route stopped being a landing page with stale claims (`HTML SOURCE → C / GCC → ELF / ISO → BOOT` only, `M2 / Partial`) and now shows the target × emitter × artifact build-path table for the direct N2/N3/N4 emitters beside the generated-C/GCC oracle they are checked against, the real COM1/debugcon evidence bytes and exit status, the real generated `kernel_main` excerpt, and an M0–M6 table with explicit verification limits. Every JavaScript hook, all eight boot choices and the shared masthead/footer are preserved (asserted by site tests); desktop and mobile render in both themes without horizontal overflow. A visual preview is still not execution evidence, and physical PC, UEFI, SMP and writable disks remain unverified. [Website system](../WEBSITE_DESIGN.md).

**M2-UX8 optional local integer annotations (development branch):** initializer-based inference reuses the current expression type checker and retains explicit types, static budgets and target restrictions. Local Linux and source-mutated kernel/Ring3 QEMU runs passed; exact-head CI and public browser verification pending. [Contract](../LANGUAGE_HUMAN_AGENT.md#m2-ux8-optional-local-integer-type-annotations-development-branch).

**M2-UX9 entrypoint lexical scope and C identifier hygiene (development branch):** local declarations in conditional/loop bodies of main/onboot now match function scoping, and compiler-generated identifiers cannot accidentally shadow source bindings. Pre-fix native Linux wrong-output regression reproduced (10 vs 12), fixed; new Linux and actual kernel/Ring3 QEMU proofs passed. CI and browser parity pending.

**M2-UX24 nested value structs (development branch):** a declared `<struct>` may be a `<field>` type, so a value type composes by value (`Rect { tl: Point, br: Point }`). Access writes the whole member path (`r.tl.x`, `pts[i].tl.x`, `<set name="r.tl.x">`) and always ends at one integer field. The document pass flattens the nesting once to one 8-byte slot per integer field named by its dotted path, so generated C, the typed IR, the direct N2/N3/N4 machine code and the browser `/live/` backend read the same table and no backend grows a second aggregate shape. Limits after expansion: 8 slots, 4 nesting levels, 16 structs. A member of an undeclared struct, a struct cycle, a path through an integer field and two paths that flatten to one slot name are positioned compile errors; a whole *nested* member value is carried by M2-UX25 below. Local evidence: the shipped Linux program prints the same bytes through `gcc -Werror` and the direct ELF, the browser HKEX reports the same values on an x86-64 CPU core, and `tests/test_nested_structs.py` (20 tests) covers layout, execution and every refusal in both front halves. BIOS QEMU, CPL3 and physical hardware NOT RUN. [Contract](../M2_NESTED_STRUCTS.md).

**M2-UX25 a whole nested member is one value (development branch):** `r.tl` is a `Point`, so it is usable wherever a `Point` value belongs — `<let type="Point" value="r.tl"/>`, `<set name="q" value="r.tl"/>`, `<set name="pts[i]" value="r.tl"/>`, a struct parameter and `<return>` — and it is a copy target with `<set name="r.tl" value="…"/>` and `<set name="rects[i].br" value="…"/>`, from a struct variable, a struct array element, a struct-returning call or another whole nested member at any accepted depth. Generated C carries the copy with one `static inline` gather helper and one scatter helper per nested member, both built from the same flattened slot table, so there is still no second aggregate shape, the parent lvalue (and its one bounds guard) is named once per copy, and value semantics hold in both directions. The typed IR, the direct N2/N3/N4 machine code and the browser refuse a whole nested value by name (`HK213_STRUCT_VALUE`), the same documented gap every whole struct value has. Local evidence: one host `gcc -Werror` program prints recorded bytes for read, write, call, return, array-element and two-level forms; eleven positioned refusals; twelve HK213 assertions on the IR side; `tests/test_nested_struct_values.py` adds 16 tests. BIOS QEMU, CPL3 and physical hardware NOT RUN. [Contract](../M2_NESTED_STRUCTS.md#m2-ux25--a-whole-nested-member-is-one-value).

**M2-UX26 struct equality and a struct value wherever the language takes one (development branch):** `a == b` and `a != b` compare two values of one declared struct type in every condition, and a struct is still never a number (no ordering, no arithmetic, no conversion, no print). Equality is defined on the canonical 64-bit slots every write already stores, so generated C needs one `static inline` helper per struct — one call per comparison, two by-value arguments, each operand built once — while the typed IR expresses the same test as a conjunction of per-slot comparisons (a disjunction of inequalities for `!=`) over the nodes every backend already lowers. There is no new IR node and no machine-code change, so the direct Linux ELF and the browser `/live/` backend compare struct variables with no change of their own; a struct array element, a call result and a whole nested member stay generated-C-only and are refused there by name (`HK213_STRUCT_VALUE`). A struct-returning call is now one struct value in every position the generated C accepts, including straight into a struct parameter (`same(p, make(i64(-7), i64(0)))`). Local evidence: one host `gcc -Werror` program prints recorded bytes for variables, a call result, one checked array element, a whole nested member and a mixed `u32`/`i64` struct; generated C and the direct ELF are byte-identical on the shared program; the browser-built HKEX reports the same values on Unicorn, including the eight-slot maximum; four positioned refusals are byte-identical on both front halves; `tests/test_struct_equality.py` adds 21 tests and `docs/TARGET_PARITY.md` adds a `struct_equality` row that the parity test re-derives for all four targets. BIOS QEMU, CPL3 and physical hardware NOT RUN. [Contract](../M2_STRUCT_EQUALITY.md).

**M2-UX28 a whole struct value on every backend:** the typed IR carries a whole struct value as one block of 8-byte slots (a struct return, a by-value struct parameter, a whole copy, one struct array element and a whole nested member such as `r.tl`), and the direct N2/N3/N4 machine code and the browser `/live/` backend lower that block with one private convention: a struct argument is the address of the caller's slots, a struct return writes through `R11` into a caller-provided block, and a whole copy is one load and one store per slot. The retired `HK213_STRUCT_VALUE` refusal no longer exists anywhere in the compiler or the catalog, and `docs/TARGET_PARITY.md` gains a `struct_values` row (`full` on Linux, Kernel, Ring3 and Browser). Local evidence: the direct Linux ELF and the Unicorn-run browser HKEX print the same recorded bytes for a program with every whole-value form, the generated-C differential runs on CI where `gcc` exists, and `tests/test_struct_value_backends.py` adds 15 tests; `tests/test_target_parity.py` re-derives the new row for all four targets. BIOS QEMU, CPL3 and physical hardware NOT RUN. [Contract](../NATIVE_BACKEND.md#211-aggregate-layout-and-calls).

**M2-UX23 value structs that function boundaries carry (development branch):** `returns="Point"` returns a struct by value, and `<let type="Point" value="source"/>`, `<set name="a" value="source"/>` and `<set name="pts[i]" value="source"/>` copy one whole struct value, where the source is a struct variable, a struct array element or a call that returns that struct. The generated C copies the canonical slots; the typed IR and the direct N2/N3/N4 backends refuse a whole struct value with `HK213_STRUCT_VALUE` instead of inventing an aggregate ABI, and `docs/TARGET_PARITY.md` plus `tests/test_struct_values.py` record that gap. `compiler/diagnostics.py` describes exactly this split, which also closes issue #242's contradictory grammar note. [Contract](../M2_LANGUAGE_CONTRACT.md).

**M2-UX11 bounded language ergonomics (development branch):** inclusive literal for, checked literal array initializers, optional main for simple apps, and raw/escaped angle operator contract. Local Linux and actual kernel/Ring3 QEMU proofs passed; fixed reference-program comparison corpus added. Human/model trials, broader static analysis and direct native backend remain separate gates. Existing safety limits and M0–M6 milestones unchanged. [Contract and evaluation plan](../M2_LANGUAGE_ERGONOMICS.md).

### M3 — memory + interrupts

**Experimental first slice (PR #38):** an opt-in, checksum-pinned Limine memory-map/HHDM handoff and 16 x 4KiB bounded USABLE physical-page pool have passed an initial BIOS QEMU and GCC UBSan run. Source-change and malformed-map negative controls distinguish a real boot from synthetic output; see [M3_MEMORY_BOOTSTRAP.md](../M3_MEMORY_BOOTSTRAP.md). An additional **opt-in native Limine framebuffer console** now passes real QEMU pixel readback and an independently verified VGA screenshot (PR #39, CI verified); see [M3_FRAMEBUFFER_CONSOLE.md](../M3_FRAMEBUFFER_CONSOLE.md). An additional opt-in 256-entry x86-64 **CPU exception IDT** now catches real #DE/#UD/#GP/#PF in QEMU, reports RIP/error/CR2 and halts instead of triple-faulting (PR #40, merged and CI verified). See [M3_EXCEPTION_IDT.md](../M3_EXCEPTION_IDT.md). A **single private 4KiB supervisor-only virtual mapping** now passes real QEMU CR3 activation, HHDM alias readback, `invlpg` revocation, restored CR3, source mutation and a genuine #PF after unmap (PR #41, merged and CI verified, opt-in experiment). See [M3_PRIVATE_PAGING.md](../M3_PRIVATE_PAGING.md). An opt-in **one-shot recoverable #PF** now allocates a zeroed owned frame in the actual CPU IDT handler and returns with `iretq`, while rejecting all unarmed faults (PR #44, merged and CI verified). Full 16-frame owner/reuse/exhaustion checks accompany it; see [M3_FAULT_RECOVERY.md](../M3_FAULT_RECOVERY.md). An opt-in **64-bit TSS with separate IST1/#DF and IST2/#PF stacks** also passes genuine BIOS QEMU fault delivery, plus combined one-shot recovery and native video (PR #46, merged and CI verified). See [M3_TSS_IST.md](../M3_TSS_IST.md). An additional **bounded three-page mapping** now runs three repeated owner-reclaim cycles with real CPU virtual/physical aliases and negative revoked-page #PF evidence (PR #47, final CI validating). See [M3_MULTIPAGE.md](../M3_MULTIPAGE.md). **M3 bounded QEMU acceptance gate PASSED on PR #47 push/PR CI** (`45105414876`/`45105421245` at `7bfa7a1`), including repeatable map/claim/unmap/release, true CPU #PF recovery/rejection, TSS/IST and negative controls. **At that historical M3 gate, M4 was next; the subsequent bounded M4-D Ring3 x2APIC/fault-survivor gate is now independently evidenced.** General-purpose VM heap, broad page fault policies, hardware IRQs/timers, SMP, lifetime ownership across tasks and physical hardware remain unimplemented; these are *not* inferred from the M3 milestone gate.

- Receive and validate boot memory map; implement bounded allocation and mapping; preserve kernel reserved regions.
- Define safe default primitives so ordinary user code cannot arbitrarily map physical memory; require explicit privileged operations.
- Add interrupt/exception handlers, logging and controlled fault tests. Do not mistake serial/debugcon output for full device support.
- **Gate:** repeatable mapping/allocation and fault-recovery evidence in QEMU with negative tests for invalid mappings and resource exhaustion.

### M4 — tasks + boundaries

**Implementation slices:** M4-A separate ring-0 kernel task stacks and explicit cooperative context switching; M4-B interrupt/time accounting and deterministic bounded scheduling; M4-C ring-3 CPL transitions, TSS.RSP0 and a minimal syscall boundary; M4-D per-task memory access permission checks, fault cleanup and regression tests. Only M4-D plus the independent-task runtime gate can complete this milestone. M4-A is a separate opt-in QEMU experiment: see [M4 task proof](../M4_TASKS.md). M4-B1 is also opt-in and proves real IRQ0/PIT timer pacing with legacy PIC only under QEMU no-APIC; [timer proof](../M4_PIT_IRQ.md). **M4-B2** is an independent opt-in QEMU x2APIC local timer proof of genuine interrupt-driven preemption of two never-yielding ring-0 tasks, with full GPR IRQ stack save/restore, source-mutation and masked-timer negative controls; [B2 validation](../M4_X2APIC_PREEMPT.md). **M4-C1** separately boots true CPL3 code on isolated user pages, executes INT 0x80 on a dedicated TSS.RSP0 stack, resumes user code via IRET and validates real CPU #GP/#PF denial of kernel read, user RO-code write and privileged I/O; [C1 proof](../M4_RING3_C1.md). **The earlier M4-A/B2 and C1 experiments alone do not provide fault-surviving concurrent user tasks.** **M4-C2** now proves two distinct CPL3 user task CR3 roots with real CPU #PF/#GP offender retirement, survivor execution, six-frame-per-task reclamation and no ownership leak in native QEMU; see [C2 fault isolation](../M4_FAULT_ISOLATION.md). C2 is a sequential opt-in probe, not combined with M4-B2 timer preemption. **M4-D1/D2** now proves a bounded, true interrupt-preempted CPL3 task scheduler with independent CR3/TSS.RSP0 and live A-#PF retirement followed by continued B execution on its original saved CPU context; repeated real QEMU and host UBSan checks cover both, plus negative controls. See [M4-D1/D2 actual x2APIC user-mode preemption and fault survival](../M4_RING3_PREEMPT.md). General-purpose syscalls, untrusted task loading, robust SIMD/FS/GS/SMP and hardware remain OPEN; **M4 production maturity is not claimed**.

- Define a small task/process model and scheduler; establish calling convention, syscall or message boundary, and ownership rules.
- Enforce user-space vs kernel-space memory isolation; handle crashes/timeouts without corrupting other tasks.
- **Gate:** two independent tasks make observable progress and forbidden user-memory access fails safely in QEMU.

### M5 — minimally useful OS

**M5-A:** a bounded read-only ROMFS stores actual source bytes inside the native ELF and passes path, mutation and real QEMU negative tests ([M5-A](../M5_ROMFS.md)). **M5-B:** real 16550 COM1 UART input provides `help`/`ls`/`cat`/`exit` with bounded line parsing ([M5-B](../M5_SERIAL_CONSOLE.md)); both are merged. **M5-C1:** a separate checked HKEX assembly executable is loaded from ROMFS into CPL3 user-only code/stack pages, performs restricted system calls, exits and reclaims frames; native QEMU and exact-head PR #70 CI/Gitleaks passed, and the bounded implementation is merged to main at `4d3d735` ([M5-C1](../M5_USER_LOADER.md)). **M5-D1 bounded gate:** an opt-in COM1 mode adds `run /apps/hello.hke`, invokes real independent Ring3 code twice, reclaims user frames, returns to the shell and rejects malformed inputs before execution. Local and exact-head PR #72 native QEMU/CI/Gitleaks passed and this slice merged as `4bcc4ca` ([M5-D1](../M5_INTERACTIVE_RUN.md)). This meets the narrow command→file→user program→controlled-invalid-input QEMU proof, **not** general OS process/fault safety. The bounded single-vCPU M4-D timer-preempted user/survivor proof is merged and hardened through PR #69, but general-process security, syscall pointer handling, untrusted executables, full M5 product maturity and real hardware remain OPEN.

**M5-E1:** native user CPU #GP(0), #PF(5/7), #UD recovery and guarded invalid Ring3 syscall ID/argument retirement are merged in PRs #77/#78 ([M5-E1](../M5_USER_FAULT_RECOVERY.md)). **M5-E2 actual x2APIC interrupt budget:** merged via PR #79 (`220e657`) after exact-head GitHub Actions and Gitleaks SUCCESS; repeated genuine Ring3 nonyielding-task timeout/shell-survival QEMU proofs pass ([M5-E2](../M5_USER_TIMEOUT.md)). **M5-E3 stress slice:** merged PR #80 (`b1bac26`) adds 3 complete QEMU boots, each interleaving 7 healthy user exits, 2 real timer expirations, 4 CPU faults, 2 invalid syscalls and a live UART shell ([E3 stress contract](../M5_PROCESS_LIFECYCLE_STRESS.md)). **M5-E3-A additional failure-preflight test extension (PR #81):** two further native ISOs combine x2APIC timeout, all four CPU exceptions, invalid syscall ID/argument, checksum-corrupted/missing/traversal program rejection **without a user task or timer being started**, followed by healthy independent ROMFS program reruns. PR #81 exact-head QEMU CI `45133520447`/`45133526808`, Gitleaks `45133523871` PASS; merged as `06112fd`. **M5-E3-B new real CPL3 trap-containment slice (local branch)** reproduces a fatal #DE and adds guarded recovery of #DE, #DB and #BP, with real QEMU 2 non-timer + 2 x2APIC boots, independent valid process reruns and legacy fail-stop controls; [M5-E1 fault contract](../M5_USER_FAULT_RECOVERY.md) contains the detailed extension evidence. Exact E3-B PR-head CI/merge are still pending. **General-purpose M5-E3 lifecycle/security and physical hardware remain OPEN**; no safe untrusted-code claim.

**M5-F1 new build-time language target (QEMU-only):** the same checked M2 HTML-shaped grammar now compiles one numeric-report program into a separate relocation-free HKEX native Ring3 image in ROMFS and executes through the existing COM1 `run` command (rather than requiring users to write x86 assembly). Local 3x actual QEMU boot, rerun/reclaim, x2APIC timeout of independent app and changed-source provenance PASS; exact new PR-head CI and merge pending. This is **not** a general HTML user runtime or a browser app; see [M5-F1 HTML→user HKEX evidence](../M5_HTML_USER_PROGRAM.md).

**M5-E3-C complementary QEMU test expansion (local branch):** after the reviewed E3-B user fault recovery, exercise a two-byte `INT $3` at code end and 7 fault classes mixed with successful user programs, actual x2APIC timeouts and bad syscalls in the existing native CI tests. This is a test-only, local PASS addition; exact new PR-head CI/merge remains pending and broader M5 process hardening is still OPEN. See [lifecycle evidence](../M5_PROCESS_LIFECYCLE_STRESS.md).

**M5-F2 opt-in verified locally:** extend shared HTML-to-native Ring3 user target with a single printable-ASCII text result. New `INT 0x80` ID 3 checks actual user RO code-page pointer/length/content before COM1 output; 3× real QEMU `run good → bad pointer/length/control → good → x2APIC timeout` and independent source mutations pass. Unsafe absolute user string relocation was identified by a real rejected syscall and corrected using position-independent C and prelink relocation checks. Exact PR-head CI/merge pending; see [M5-F2 checked text syscall](../M5_HTML_USER_TEXT.md). This is not general user pointer access, arbitrary/untrusted app execution or Unicode text support.

**M5-F3 (local proof):** using the same HTML language, repeated numeric or ASCII `<print>` results inside capped loops/branches now compile to Ring3 code. The frontend statically caps worst-case reports at eight; independently the actual CPL3 syscall handler counts up to eight per user process and retires a handcrafted ninth-call executable without killing the native COM1 shell. Three real QEMU boots (each two HTML programs, ninth-call rejection, real x2APIC timeout and original kernel return), altered user text and kernel HTML native ISO/output proofs PASS. Exact new PR-head CI and merge pending. See [M5-F3 repeated user output](../M5_HTML_MULTI_REPORT.md).

**M5-F4 HTML user exit status (merged PR #92):** a bounded optional `<halt code="0..255"/>` now compiles through the same M2 HTML source to the real CPL3 syscall-1 exit argument and reports nonzero status to the native COM1 shell after reclaim. Three repeat QEMU boots with a real invalid-exit-256 program, final-byte syscall-7, CPU fault, x2APIC timeout and independent healthy reruns PASS; 0/7/255 each build a distinct ISO, and legacy/kernel/Linux semantics remain unchanged. See [M5-F4 exit status proof](../M5_HTML_EXIT_STATUS.md). PR #92 exact-head native QEMU CI/Gitleaks PASS and merged `162aa4c`; full M5 process security and M6 physical boot still OPEN.

**M5-F5 full unsigned 64-bit HTML user reports (merged PR #93):** correct a confirmed shared-compiler/kernel ABI mismatch: `u64` source values above 9999 previously triggered invalid syscall denial. In the opt-in HTML user target only, ID 2 accepts 0..UINT64_MAX and a bounded native 20-digit decimal formatter writes actual COM1 output; legacy assembly probes retain the old <=9999 contract. Three genuine QEMU boots interleave large reports, valid exit status, a ninth-call denial, real x2APIC timeout, six-frame reclamations and healthy reruns. Compile-time >UINT64_MAX and nine-report sources are still denied; [M5-F5 actual CPU contract](../M5_HTML_U64_OUTPUT.md). PR #93 exact-head QEMU CI and Gitleaks PASS, merged `b88c182`; M6 physical hardware remains NOT RUN.

**M5-E3-E CPU #UD with corrupted user RSP (merged PR #94):** confirmed genuine QEMU exit 45 pre-fix after `xor RSP,RSP; UD2` despite M5-E3-D timer recovery. New owner-only exact 40-byte CPU frame on TSS.RSP0 policy safely retires only known active CPL3 #UD tasks, preserving strict exceptions and previous timer path; real x2APIC/no-timer QEMU, legacy fail-stop and host forged-frame negatives PASS ([detailed proof](../M5_USER_BAD_UD.md)). PR #94 exact-head QEMU CI/Gitleaks PASS, merged `b4628d7`; M5-E3 broader safety and M6 physical remain OPEN.

**M5-E3-F poisoned user RSP and real divide error (merged PR #95):** independent pre-fix QEMU confirms kernel-fatal #DE exit45. E3-E's exact 40-byte CPU frame/owner guard is reused for only the two fault-class, no-error-code vectors #DE/#UD; existing error-code and trap guards are unchanged. Real QEMU 3×4 malicious user task retirements, 3×5 healthy HTML reruns, no-timer and legacy fatal controls, host UBSan negatives PASS; [M5-E3-F scope/acceptance](../M5_USER_BAD_DE.md). PR #95 exact-head QEMU CI/Gitleaks PASS, merged `3b95090`; M5-E3 overall and M6 physical remain OPEN.

**M5 Web Live (public GitHub Pages native browser proof; merged PR #96):** serve a dedicated `/live/` page with actual read-only HTML-derived user source, exactly compiled native ISO and SHA-256 manifest. Native QEMU proves COM1 help/ROMFS/run twice/exit with real Ring3 U64/exit 7, while local Chromium 158 v86 has independently shown real SeaBIOS VGA/COM1, actual Ring3 U64/exit7 twice and live UART commands; PR #96 QEMU CI/Gitleaks PASS, merged `b1aad1e`; Pages run `45153958869` SUCCESS and actual public Chromium boot/real Ring3 U64 output + status7 twice independently VERIFIED. The no-timer browser image does not assert x2APIC compatibility. See [Web Live build and evidence](../M5_WEB_LIVE.md).

**M5-E3-G real CPU #GP with corrupted user RSP (local branch):** the exact 48-byte CPU error-code exception frame is verified independently of prior 40-byte no-error-code #UD/#DE checks; only a currently owned CPL3 task is retired on the proven bad-user-RSP #GP. The original kernel-fatal exit45 was reproduced and actual native QEMU 3×4 hostile GP tasks / 3×5 healthy HTML reruns now PASS; see [E3-G error-frame gate](../M5_USER_BAD_GP.md). PR/CI and M6 physical remain OPEN.

**M5 Web-Live B HTML source inside ROMFS (branch):** embed byte-for-byte original user HTML as `/source.html` alongside its genuinely compiled HKEX; real QEMU and Chromium COM1 `cat` readback match raw SHA-256-verified source, then `run` executes real Ring3 user code. Public Pages deployment and exact PR-head CI remain PENDING. See [Web Live provenance](../M5_WEB_LIVE.md).

**M5-E3-H poisoned RSP true CPU page-fault IST2 (local feature branch):** independently reproduced fatal #PF5 error5/CR2 on real QEMU prior to patch. Now only trusted actual IST2 six-word CPU frame, active owner/private CR3 and properly scoped PF error5/7 can retire the current task; a real QEMU 3×(5 bad-user PF + 6 healthy HTML + genuine x2APIC timeout) positive suite, no-timer, legacy/error4 fail-stop, host UBSan negatives PASS. Full CI/merge pending. [Detailed proof](../M5_USER_BAD_PF.md).

**M5-E3-I actual Ring3 #DB/#BP with poisoned user RSP (local feature branch):** pre-fix real QEMU proved fatal CPU vector1/3 code-end trap RIP, exit45. Owner-only exact 40-byte TSS.RSP0 frame and **trap-specific one-past-code-end RIP** validation now retires the known task, preserving unrelated fault/error-code policies. Real QEMU 3×(5 trap retirements+6 healthy HTML reruns+1 x2APIC timeout), no-timer and legacy fail-stop negatives, GCC UBSan O0/O3 PASS. Exact PR-head CI/merge and physical PC remain pending. [M5-E3-I evidence](../M5_USER_BAD_TRAP.md).

**M5-E3-P owned CPL3 legacy GDT selector #GP error word (2026-12-12):** a trusted CPL3 `movw $0x10,%ax; movw %ax,%ds` raises a real CPU #GP with selector error word `0x10` and previously killed the whole UART shell (QEMU exit45) even with an intact user stack. Vector-13-only `htmlk_m5_gp_selector_error()` now admits exactly the 16-bit EXT=0/IDT=0/non-zero-index selector form in both the strict frame policy and the poisoned-RSP wrapper; all other non-zero error words and legacy modes stay fail-stop. No-timer + 3× x2APIC QEMU retirements with reclaim and healthy reruns, host UBSan O0/O3 negatives PASS locally. [Evidence](../M5_USER_BAD_GP.md).

**M5-E3-Q a real x87 error becomes an owned `#MF` (merged PR #188, `2cb220e`):** the handoff left `CR0.NE` clear, so an unmasked x87 error inside a loaded Ring3 task was silently ignored (the task continued with a NaN), and once `CR0.NE` was set the same program's genuine `#MF` (vector 16) killed the whole UART shell (real QEMU exit 45, `V=10`) with an intact or a poisoned user RSP. The loader now owns `CR0.NE|MP` for the app lifetime and restores the exact `CR0` with a read-back check, and a separate vector-16 classifier and owner proof retire only the owned task without widening the `#DE/#UD` contract; `#NM/#XM/#AC` stay fail-stop. 3/3 real x2APIC lifecycle boots, no-timer runs, legacy fail-stop and host UBSan negatives PASS. [M5-E3-Q proof](../M5_USER_BAD_MF.md).

**M5-E3-S owned control transfers outside the verified image (merged PR #193, `eceba9f`):** seven trusted CPL3 programs that branched into their own code-page tail, into a non-canonical or unmapped address, into the supervisor half or onto an executable private stack each killed the live shell (real QEMU exit 45), because the RIP bound was a content property of the image rather than an ownership property of the task. Three new owner proofs admit exactly those out-of-image faults after the existing strict and bad-RSP gates reject, never inspect the saved user RSP, and leave supervisor/forged frames and legacy M5-C1 fail-stop. Three x2APIC boots assert 5 retirements, 5 six-frame reclamations and 5 healthy reruns per boot. `#NM`, `#XM` (QEMU TCG never delivers it), `#AC`, non-NX CPUs, SMP, UEFI and physical hardware remain OPEN. [M5-E3-S proof](../M5_USER_OFFIMAGE.md).

**M5 Web-Live C locally edited compiled HTML user ISO (local feature branch):** user-provided HTML source can be compiled by the existing Python/GCC native toolchain into a real ISO with an immutable ROMFS source snapshot, then chosen as a local browser File input alongside the matching HTML without uploads. Local QEMU and isolated Chromium verified modified u64 output, code9, actual ROMFS byte equality and six-frame reclaim; the hosted static Pages itself does **not** compile visitor-edited HTML. Exact PR-head CI/merge and public Pages verification pending. [Reproduction](../M5_WEB_LOCAL_ISO.md).

- Prioritize an input/output terminal and deterministic RAM-backed or embedded filesystem before broad hardware drivers.
- Add a simple user program loader, error reporting and minimal command interaction.
- **Gate:** boot the image, enter a command, read an embedded file, execute a separate program, and report controlled invalid-input behavior.
- **Defer:** browser, Wi-Fi/GPU/USB stacks, multiplayer, installers, gaming support, production-grade disk write operations.

**M5 Web-D real BIOS-first guest boot journal (merged PR #110):** attach actual VGA and UART event handlers before starting virtual CPU (`autostart:false`), record bounded observed SeaBIOS/CD boot and guest COM1 messages with browser reception timestamps, pause/step/replay/scrub recorded events while guest continues at native emulator speed; allow VGA canvas to fill panel width. In local actual Chromium, native CPU boot captured real SeaBIOS, DVD/CD boot, M3_IDT_READY, M5_CONSOLE_READY, then replayed from first event without changing live CPU state; canvas filled full 712px panel. Node negative and static CI/Pages gates included. **Actual public Chromium BIOS/COM1 and QEMU/local tests, PR #110 exact-head CI/Gitleaks and public Pages PASS; physical real-PC boot NOT RUN.** [Evidence](../M5_WEB_BOOT_JOURNAL.md).

### M6 — carefully scoped physical compatibility

- Build a supported-device list and safe rollback/restore procedure; prefer a spare computer or removable media.
- Never flash firmware, auto-partition disks, or write to production storage as an initial test.
- Capture boot stage, CPU/firmware, input/output observations and failure logs separately from QEMU tests.
- **Gate:** exact tested hardware, controlled repeatable result, and documented limitations. A single device PASS is **not** universal compatibility.

## Always-on workstreams / 모든 단계 공통

| Track | What agents and humans must keep aligned |
| --- | --- |
| **DX / accessibility** | Human-readable examples, beginner quickstart, non-jargon error messages, CI log reproduction |
| **Evidence / quality** | Parser invalid cases, regression map, property/fuzz inputs where justified, QEMU and physical claims kept separate |
| **Safety / security** | Strict input grammar, checked memory ranges, unsafe boundaries, sandboxed QEMU, supply-chain pins and license review |
| **Performance** | Native AOT execution without a mandatory browser/VM; use [PERFORMANCE.md](../PERFORMANCE.md) for fair C++/Rust baselines, runtime overhead, code size and regression evidence; no unsupported speed claims |
| **Integration / release** | Reproducible builds, deterministic artifacts, public-safe agent identity, no unapproved Pages/release deployment |

## Risk register and stopping conditions

See [PROJECT_RISKS.md](../PROJECT_RISKS.md) for severity, prevention and observable evidence. The most immediate architectural blockers are **boot integration (R1)**, **custom HTML parser semantics (R2)**, and **language usability vs unsafe low-level capabilities (R3)**.

**Do not promote a milestone if:** boot is simulated by a webpage, the artifact cannot be reconstructed, tests are reduced to pass, an unknown parser construct is silently accepted, external source cannot be verified, or real-hardware claims lack observed evidence.

## Using the roadmap in GitHub Issues / for agents

- Use `python3 scripts/roadmap.py --check` to validate the table or `python3 scripts/roadmap.py --json` to get a **read-only structured plan** for an agent. Neither command claims completion or locks a task.
- Open an Issue using the [roadmap task template](../../.github/ISSUE_TEMPLATE/roadmap-task.md).
- Use one milestone ID, define observable outcome, dependencies, source/test files and evidence class.
- Agents read [AGENTS.md](../../AGENTS.md) → this roadmap → [CODEMAP.md](../../CODEMAP.md) → relevant source/tests; check current PR overlaps before writes.
- On completion reference exact revision/PR, tests and unrun checks; update **STATUS**, not this document, to record measured progress.
- For language semantics that change compatibility or memory safety, record an explicit **proposed** decision in [DECISIONS.md](../DECISIONS.md) before treating it as confirmed.

## References

- [OSDev Getting Started](https://wiki.osdev.org/Getting_Started) — OS development prerequisites and prioritization
- [OSDev Limine Bare Bones](https://wiki.osdev.org/Limine_Bare_Bones) — native 64-bit first boot path
- [WHATWG HTML parsing](https://html.spec.whatwg.org/multipage/parsing.html) — HTML parser semantics are not a kernel execution model

**M5-F1 (merged PR #83):** the existing typed HTML-like language now produces a bounded native Ring3 HKEX user image with `<print value="..."/>` for a single unsigned numeric result. Real COM1 QEMU boot verified source HTML changes user output and independent kernel HTML changes native output; exact-head CI/Gitleaks PASS (`b38adf0`). See [HTML user program proof](../M5_HTML_USER_PROGRAM.md). This is not an arbitrary ELF loader, string syscall API or M5 product-complete claim.

**M5-E3-C local guard proof:** an actual CPL3 invalid saved RSP during `INT 0x80` previously halted the whole live kernel; the new guarded task-origin/TSS/CR3/owner validation allows only the offending user process to retire while subsequent HTML-compiled programs continue. Four native QEMU boots (two with x2APIC), host UBSan O0/O3, and legacy fatal negatives pass locally. New PR/CI/merge are pending, and malformed user state interrupted by a *timer* remains a separate security/failure gate. See [M5-E3-C](../M5_USER_SYSCALL_FRAME.md).

**M5-E3 EOF syscall boundary follow-on (PR #89, local proof):** real x86-64 `INT 0x80` at the final user instruction saves RIP exactly at the end of its checked HKEX image; a legitimate terminal syscall can be honored without returning to unverified bytes, while a report or other nonterminating syscall at the same boundary now retires only the identified Ring3 process. Tested with genuine no-timer/x2APIC QEMU plus legacy fail-stop controls; PR #89 exact-head QEMU CI/Gitleaks PASS and merged `9bcf037`. [Contract](../M5_USER_SYSCALL_EOF.md). M5 production security/M6 remain OPEN.
**M5-E3-D local CPU timer IRQ containment:** after an actual independent QEMU proof that one Ring3 program can corrupt its own RSP and cause the timer to fail-stop the entire shell, the opt-in E2 IRQ handler now uses a separate CPU/TSS/owner check to retire only that verified offending user task, preserving normal IRQ frame checks. Three actual QEMU boots each reclaim 4 malformed infinite-loop tasks and run 5 HTML-compiled text apps successfully; masked-timer negatives remain. PR #90 exact-head CI/Gitleaks PASS and merged `16d4291`; other exception vectors and physical hardware remain OPEN ([full proof](../M5_USER_BAD_IRQ.md)).

**M2-UX12 input-dependent language evaluation (development branch):** five
matched pure-integer HTMLK/Python tasks with independent seeded oracle,
bounded isolated Linux execution, documented/plain prompts, and trial
summary preserving failures/missingness. Local reference and negative tests
passed; real model trials, human trials, held-out generalization and model
token/latency measurements remain open. [Evaluation contract](../M2_FUNCTION_EVAL.md).

**M2-UX13 bounded model trial runner (development branch):** opt-in loopback
chat-completions client, frozen paired trial plan, explicit request caps,
independent grading, generic repair, private local evidence, failure/missing
denominators. Local synthetic HTTP + actual native grading integration passed.
Actual model provider access and model/human evaluation remain open.
[Contract](../M2_MODEL_TRIALS.md).

**M2-UX14 branch-sensitive static bounds (development branch):** preserve existing numerical limits while bounding mutually exclusive paths by their maximum rather than sum, including expanded function calls. Correct literal cast array indices without removing runtime guards. Native Linux/QEMU evidence; [contract](../M2_STATIC_BOUNDS.md).

**M2-UX15 literal arithmetic index validation (development branch):** detect
constant out-of-range indices before execution, using canonical integer
width, cast, division and shift semantics. Preserve dynamic faults and all
runtime guards. Native arithmetic comparison, Linux/QEMU regression and
existing generated-C parity; variable range propagation remains separate.
[Contract](../M2_STATIC_BOUNDS.md#m2-ux15--literal-only-arithmetic-index-checks).

**M2-UX17 canonical formatter `htmlk fmt` (merged PR #170; exact PR-head CI and merged main CI PASS):**
`scripts/htmlk_fmt.py` gives HTMLK source one deterministic layout and proves
before anything is printed or written that the canonical front-end still
accepts it, that the formatted text reparses to the identical typed tree and
typed IR, and that every target that accepted the original generates
**byte-identical C**. Layout is idempotent, `<print>` output bytes are never
re-touched, attribute order and values are preserved, and `<program>`/`<main>`/
`<for>` spelling is kept. `--check` exits non-zero with a unified diff and a
`fmt` version-1 JSON document for CI and agents; `--write` replaces only
regular files atomically, refuses symlinks, directories and files edited after
reading, and writes nothing when any file in the batch fails. Invalid syntax
fails closed through the shared version-1 diagnostic document. Local Python
and CLI tests plus the full native QEMU suite passed on the PR head and on
merged `main`; a QEMU boot of a *formatted* program and any measured usability
study remain separate gates. [Formatter contract](../LANGUAGE_HUMAN_AGENT.md#m2-ux17-canonical-formatter-htmlk-fmt-merged-pr-170).

**M2-UX18 error catalog `htmlk explain` (Issue #104, development branch):**
`scripts/htmlk_explain.py` holds one entry per emitted `HK*` code and
`htmlk explain CODE|--list [--json]` serves it to a beginner at a terminal or
an agent parsing JSON: what the code means, why it happens, what to write
instead, the related codes and documents, and a **minimal failing example next
to a minimal fixed example**. For a source error both examples are real HTMLK
programs compiled by the same typed compiler, and the entry records the exact
line, column and hint the failing program produces. An unknown code is
`HK005_EXPLAIN` through the shared version-1 failure document; `explain` never
compiles, builds, runs or writes anything. `tests/test_htmlk_explain.py`
reproduces every failing example's code/position/hint, accepts every fixed
example through the same tool, and requires every `HK###` literal under
`compiler/` and `scripts/` to be explained. Two diagnostics were made
reachable for it: the root `arch` rejection is now its own message mapped to
`HK104_ARCH`, and a symlink source maps to `HK003_FILE`. Local Python and CLI
tests; exact PR CI, merge and any usability study remain separate gates.
[Error catalog](../LANGUAGE_HUMAN_AGENT.md#m2-ux18-error-catalog-htmlk-explain-issue-104).

**M2-UX20 flat branch chains `<elseif>`/`<elif>` (merged PR #207; exact PR-head CI and merged main CI PASS):**
`<elseif test="...">` (alias `<elif>`) continues the `<if>` before it at the
same level and one statement-level `<else>` closes the chain, replacing one
`<else><if>` indentation level per branch. The parser lowers the chain into the
existing statement tree, so generated C is byte-identical to the nested spelling
for kernel, Linux and Ring3, the typed IR lowers to the same `IfIR`, and the
native backend is unchanged; the nested `<else>` inside `<if>` keeps its
meaning. Placement errors are one positioned code (`HK108_CHAIN`) in the
existing diagnostic catalog, a chain branch costs one node and one open element
instead of two, and every static bound (largest branch for work/output,
64 iterations, 16 KiB output, arrays, functions, Ring3 reports) is unchanged.
Local Linux C execution, direct-backend ELF execution, typed-IR evaluation,
formatter/grammar/CLI coverage and negative controls pass, and
`scripts/test_else.py` runs the chain example and a source-mutated copy through
its existing Linux and real BIOS QEMU path, which passed on the PR head and on
merged `main`; any measured usability study remains a separate gate.
[Contract](../M2_BRANCH_CHAINS.md).

**M2-UX21 `<switch>` and struct members (merged PR #216; exact PR-head CI and merged main CI PASS):**
`<switch expr="...">` holds one typed subject and only `<case value="...">` children plus at most one final `<default>`. The parser lowers it while it reads it into the existing `<if>/<else>` statement tree, so generated C is byte-identical to the hand-nested spelling for kernel, Linux and Ring3, the typed IR lowers to the same `IfIR` chain and the direct x86-64 backend is unchanged; a case value is an integer literal, values are unique after normalisation, a case never follows the `<default>`, a switch without a case is refused and at most 64 cases bound the lowered depth. A subject that is not a bare variable or literal is bound to one `htmlk_switch_N` temporary so it is evaluated exactly once, as in C and Zig. `params="p:Point"` declares a by-value struct parameter (the callee owns a copy) and `<array type="Point" length="3"/>` a fixed-length struct array whose fields are read as `pts[i].x` and written as `<set name="pts[i].x">` through the same index rule and runtime guard as a scalar element. N2/N3/N4 now lower those same nodes directly. `HK110_SWITCH` diagnoses switch shape and `HK212_NATIVE_SCOPE` identifies Ring3 package limits. The browser exporter still needs parameter copies and array fields. [Contract](../M2_SWITCH_STRUCTS.md).

**M2-UX16 first-run starters and one failure contract (merged PR #165; exact PR-head CI and newest main CI PASS):**
`htmlk starters` and `htmlk new` ship five templates from `examples/starters/`
that the canonical compiler verifies for every target they declare before a
file is ever written, so a first file already compiles and its printed values
are declared for agents. `run`, `build`, `bundle` and `new` failures now use
exactly the `check --json` version-1 document and the same
file:line:column/caret/hint text, and misuse codes (`HK004_TEMPLATE`,
`HK006_DEST`, `HK310_TOOLCHAIN`) say what to do next. Local Python and CLI
tests plus real Linux/Ring3 build of a created file; actual QEMU boots and
any measured usability study remain separate gates.
[First-run contract](../LANGUAGE_HUMAN_AGENT.md#m2-ux16-first-run-starters-and-one-failure-contract-merged-pr-165).
