# HTML Kernel OS — current status

**Scope:** this page is the canonical summary of what is implemented and what
evidence exists in this repository. It is not a roadmap or a release promise:
planned work and pass/fail gates live in [ROADMAP.md](ROADMAP.md). The full
pre-reorganization status table and every chronological milestone record
(PR numbers, SHAs, CI run IDs, captured COM1 bytes, measurements and
limitations) are preserved verbatim in the
[status history archive](archive/STATUS_HISTORY.md).

**Last curated snapshot:** 2026-12-30 at `main` `0e0e601` (2026-12-29 UTC).
Later commits can change this; always compare with the current default branch,
source/tests and exact-head CI. The original baseline was the 2026-11-22 public
prototype (`42d0a9c`).

## Current state at a glance

| Area | State | Evidence and boundary | Details |
| --- | --- | --- | --- |
| **M0** — HTML-like source → freestanding C → x86-64 object | ✅ Implemented (prototype) | Restricted HTML-like grammar, typed validation, generated C and relocatable ELF object; parser/codegen tests | [ARCHITECTURE.md](ARCHITECTURE.md), [M2_LANGUAGE_CONTRACT.md](M2_LANGUAGE_CONTRACT.md) |
| **M1** — real QEMU BIOS boot of the HTML-derived kernel | ✅ PASS (local + CI) | Reproducible Limine ISO from `examples/kernel.html`; modified-source provenance and negative controls; PR #13 CI `45027891902`; one live Chromium browser boot also passed | [ROADMAP.md](ROADMAP.md), [STATUS_HISTORY.md](archive/STATUS_HISTORY.md) |
| **M2** — readable systems language | 🟡 Verified bounded subset | u32/u64/i32/i64/bool, arithmetic, division/remainder, bitwise, branches, `elseif`, `switch`, bounded loops, functions, arrays, bytes, value structs (flat/nested/equality/whole values), modules, stdlib, diagnostics; generated C plus direct N2/N3/N4 and browser `/live/` where documented | [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md), [TARGET_PARITY.md](TARGET_PARITY.md), [M2_LANGUAGE_CONTRACT.md](M2_LANGUAGE_CONTRACT.md) |
| **M3** — memory and fault handling | 🟡 PASS, bounded opt-in QEMU slices | Limine memory map/HHDM, framebuffer console, fail-stop exception IDT, private CR3 paging, owned-frame recovery, TSS/IST, multi-page maps, bounded kernel heap and heap VM window; not a general VM manager or driver set | [M3_MEMORY_BOOTSTRAP.md](M3_MEMORY_BOOTSTRAP.md), [M3_KERNEL_HEAP.md](M3_KERNEL_HEAP.md), [M3_EXCEPTION_IDT.md](M3_EXCEPTION_IDT.md) |
| **M4** — scheduling and privilege separation | 🟡 PASS, bounded single-vCPU QEMU | Cooperative kernel tasks, PIT/PIC IRQ pacing, x2APIC preemption, CPL3 + `int 0x80`, two-CR3 fault containment, CPL3 timer preemption and surviving user fault; no SMP, no production process API | [M4_TASKS.md](M4_TASKS.md), [M4_RING3_C1.md](M4_RING3_C1.md), [M4_RING3_PREEMPT.md](M4_RING3_PREEMPT.md) |
| **M5** — minimally useful operating environment | 🟡 In progress — bounded runtime hardening | Read-only ROMFS, real COM1 console, `run` of an independent Ring3 HKEX, dual-HKEX process creation/wait/cancel and Ring3 IPC, guarded CPU fault/timeout recovery, HTML-authored Ring3 user programs (text/u64/i64/exit status), per-task x87/SSE/segment context; all opt-in experiments | [M5_ROMFS.md](M5_ROMFS.md), [M5_SERIAL_CONSOLE.md](M5_SERIAL_CONSOLE.md), [M5_INTERACTIVE_RUN.md](M5_INTERACTIVE_RUN.md), [M5_DUAL_HKEX.md](M5_DUAL_HKEX.md) |
| **M6** — carefully scoped physical compatibility | ⏳ NOT RUN | No physical PC, firmware or UEFI evidence; QEMU and browser emulation do not establish hardware compatibility | [ROADMAP.md](ROADMAP.md) |
| **N2** — direct x86-64 backend for Linux | ✅ LOCAL + CI PASS | Real machine-code ELF without a C compiler in the path (PR #163); optimization ledger through N2.57; no throughput claim for N2.57 | [N2_NATIVE_BACKEND.md](N2_NATIVE_BACKEND.md), [PERFORMANCE.md](PERFORMANCE.md) |
| **N3** — direct x86-64 Ring3 HKEX | ✅ LOCAL PASS | Real CPL3 execution in BIOS QEMU with events identical to the generated-C/HKEX path | [N3_NATIVE_BACKEND.md](N3_NATIVE_BACKEND.md) |
| **N4** — direct x86-64 kernel ELF object | ✅ LOCAL PASS | Directly emitted kernel object linked with the boot runtime and booted in real BIOS QEMU; traces identical to the C kernel | [N4_NATIVE_BACKEND.md](N4_NATIVE_BACKEND.md) |
| **Linux userspace target** | ✅ LOCAL + CI PASS | Same parser/language compiled to native Linux ELF (generated C and N2); stdin/stdout/args, `<input>`, `<read>`, `<halt code>`, stderr stream, stdlib modules | [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md), [TARGET_PARITY.md](TARGET_PARITY.md) |
| **Browser Boot Lab and M5 Live** | ✅ LIVE BOOT PASS in one Chromium/Playwright environment | The public Boot Lab now has 8 demos and defaults to the M3 framebuffer `video` image; the dedicated Web Worker guest CPU is a local browser pass; mobile and other browser engines are NOT TESTED | [M5_WEB_LIVE.md](M5_WEB_LIVE.md), [BOOT_LAB_LIVE_TRACE.md](BOOT_LAB_LIVE_TRACE.md) |
| **Project website** | ✅ Deployed | Project-scoped GitHub Pages site; published delivery contract check on 2026-12-13: 0 errors, 2 warnings, 14 notes across 44 assets | [WEBSITE_DESIGN.md](WEBSITE_DESIGN.md) |
| **C++/Rust-class performance** | 🎯 Goal and exploratory measurements only | Fixed-kernel and whole-program measurements recorded with their confounders; no CPU-throughput, kernel-performance or release claim | [PERFORMANCE.md](PERFORMANCE.md) |
| **General-purpose OS pieces** | ⛔ NOT IMPLEMENTED | General-purpose VM allocator, APIC/IOAPIC device drivers, SMP, user-space file service and writable disk filesystem | [ROADMAP.md](ROADMAP.md) |

M3–M5 features are **bounded opt-in experiments** with positive and negative
QEMU tests, not production counterparts. See
[PROJECT_RISKS.md](PROJECT_RISKS.md) for assumptions and hazards, and
[DECISIONS.md](DECISIONS.md) for confirmed versus proposed scope.

## Evidence classes

- **SOURCE:** checked-in code, docs, parser tests.
- **LOCAL BUILD:** executable command and observable compiler artifact from a named environment.
- **CI:** passing run tied to exact commit SHA and job; only covers steps actually run.
- **QEMU BOOT:** real bootable artifact, captured boot log and exit assertion in an emulator.
- **PHYSICAL BOOT:** exact hardware/firmware target, reproducible observed log, and recovery safeguards.

These are not interchangeable. CI can verify code generation without proving a
kernel was executed. Use [VALIDATION.md](VALIDATION.md) for the criteria.
A cancelled or skipped CI job is neither a pass nor a failure.

## Capability matrix (current summary)

| Capability | State | Evidence or boundary |
| --- | --- | --- |
| Restricted HTML-like grammar and freestanding C generation | IMPLEMENTED (prototype) | `compiler/htmlk.py`, `tests/test_compiler.py`; UTF-8 output to debugcon port 0xE9 and COM1 0x3f8 |
| Parser, static-site and contract tests | LOCAL PASS / CI PASS | `tests/` and `scripts/test_*.py`; exact counts per PR are in the [archive](archive/STATUS_HISTORY.md) |
| M2 typed integers, `bool`, arithmetic, division/remainder, bitwise, loops, branches, `elseif`, `switch` | LOCAL + CI QEMU PASS; browser M2 PASS | Generated C Linux/QEMU differential and browser `/live/`; direct backend shares the typed IR |
| Functions, scopes, recursion, void returns | PASS on Linux + kernel/Ring3 | Typed functions with up to 6 parameters on Linux and 4 on kernel/Ring3, bounded recursion (4,194,304-byte stack budget, `HTMLK_STACK_OVERFLOW`) |
| Checked arrays and `bytes` | PASS | Arrays: length 1..64 on kernel/Ring3 and 1..65536 on Linux; bytes length 1..65536; static and runtime bounds checks with `HTMLK_ARRAY_BOUNDS` |
| Value structs, nesting, equality, whole struct values | PASS on generated C, typed IR, direct N2/N3/N4 and browser | Up to 8 flattened slots, 4 nesting levels, 16 structs; struct pointers/references remain NOT IMPLEMENTED |
| Static modules and `examples/stdlib/` | LOCAL PASS; PR/merged-main CI | `<import>` composes function fragments; `bits64`, `array`, `text` and other stdlib modules listed in [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md) |
| CLI, formatter, error catalog, starters, LSP, public grammar | PASS | `scripts/htmlk.py` (`check/build/run/fmt/explain/starters/new/bundle`), `--describe --json`, `htmlk --native`, LSP over stdio |
| Browser compiler (WebAssembly Python and browser HKEX) | PASS (CI + public Chromium) | `site/live/` compiles canonical compiler bytes in Pyodide and lowers typed IR to HKEX in `site/live/x86.mjs`; exact listing and guest boot evidence in [M2_BROWSER_HKEX.md](M2_BROWSER_HKEX.md) |
| M3 memory-map/HHDM, framebuffer, IDT, paging, frame ownership, TSS/IST, multi-page, kernel heap | PASS (bounded opt-in QEMU) | [M3 docs](README.md) and [STATUS_HISTORY.md](archive/STATUS_HISTORY.md) |
| M4 tasks, PIT/PIC, x2APIC preemption, CPL3, fault isolation, CPL3 preemption | PASS (bounded single-vCPU QEMU) | [M4 docs](README.md) and [STATUS_HISTORY.md](archive/STATUS_HISTORY.md) |
| M5 ROMFS, COM1 console, `run`, dual-HKEX process creation, HTML user apps, guarded fault/timeout/context recovery | PASS (bounded opt-in QEMU) | [M5 docs](README.md); evidence classes are QEMU boot plus CI, not physical hardware |
| Guest CPU in a dedicated Web Worker on both emulator pages (M5-Web-E) | LOCAL BROWSER PASS on assembled Pages artifact | CI covers static contracts only (no browser); see archived row for measured timings and limits |
| Physical PC boot / UEFI / mobile browsers / Safari / Firefox | NOT RUN / NOT TESTED | No claim; browser emulation and QEMU are not hardware support |
| Independent security audit, production OS support | NOT CLAIMED | This is a research compiler and minimal boot experiment |

## Key limits

- **Physical hardware:** no physical PC, firmware or UEFI boot has been run.
- **Bounded experiments:** M3–M5 features are opt-in, single-vCPU or narrow
  proofs. They do not imply a general-purpose memory manager, production
  scheduler, secure arbitrary third-party application sandbox, general hardware
  drivers or a writable disk filesystem.
- **Open language work:** real human usability evaluation and fair
  C++/Rust benchmarks remain open M2 extension goals; struct pointers and
  references, heap allocation and namespaces are NOT IMPLEMENTED.
- **Browser coverage:** Boot Lab and M5 Live passed in one Chromium/Playwright
  environment; mobile, Safari, Firefox and sustained-load guests are NOT
  TESTED. Multicode `cpu_cores` still needs cross-origin isolation that GitHub
  Pages cannot send.
- **Performance:** the performance page is a goal and an exploratory
  measurement ledger, not a speed claim.
- **License:** no repository license has been selected yet.

## Verification snapshot

| Check | Recorded state | Notes |
| --- | --- | --- |
| Exact-head CI (`Validate prototype`) | The only record of what automation actually executed | PR-head and merged-main `test` jobs ran the unit/static suite, QEMU/ISO suite, CodeQL, Gitleaks, Agent standards and dependency review; exact run IDs stay in the [archive](archive/STATUS_HISTORY.md) |
| Local Python tests in a bare container | Run; gcc/Node/QEMU cases skip without those tools | A local failure set must be compared with `origin/main` in the same container (as recorded in archived rows) |
| Native object compile (`gcc -Wall -Wextra -Werror`) | PASS in CI `test` job | Requires host gcc |
| QEMU BIOS boot proofs | PASS in CI `test` job and recorded local runs | `scripts/test_*.py`; each feature page names its script and negatives |
| Browser (Chromium/Playwright) | PASS for Boot Lab and M5 Live in one Chromium environment | No browser is installed in CI; mobile/other engines NOT TESTED |
| Physical hardware | NOT RUN | No claim |
| Documentation checks | `python3 scripts/check_docs.py`, `python3 scripts/roadmap.py --check`, `python3 scripts/agent_feature_map.py validate` | Run on every PR; Markdown-only PRs run these in the cheap docs lane, `site/`-only PRs in the static site lane |

## Latest verified deliveries (newest first)

| Date | Change | Commit | Evidence | Details |
| --- | --- | --- | --- | --- |
| 2026-12-30 | PR #433 — N2.57: range-test equality chains, a 32-bit buffered count, LEA capacity check and loop-if constant folding (Linux-only, `_optimize_operands` gate) | `0e0e601` | 11 fixed kernels 258 / 887 → 256 / 879 (loop-constants 67 → 59 B; other ten unchanged); 14 algorithm programs 2,901 / 10,450 → 2,875 / 10,380 (−26 insns, −70 B, −0.90 % insns, −0.67 % B in `.text`); `.data` stays 1,854 B; runtime bounds checks 2 → 2; `test_native*` 714 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (160 corpus keys, 0 mismatches); no timing claim | [N2 §61](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-30 | PR #429 — N2.56: bottom-tested write loop, rotated indexed for, and a codegen size combination (Linux-only, `_optimize_operands` gate) | `0076560` | 11 fixed kernels 259 / 890 → 258 / 887 (invariant-prefix 62 → 59 B; other ten unchanged); 14 algorithm programs 2,974 / 10,690 → 2,901 / 10,450 (−73 insns, −240 B, −2.45 % insns, −2.25 % B in `.text`); `.data` stays 1,854 B; runtime bounds checks 2 → 2; `test_native*` 706 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (160 corpus keys, 0 mismatches); no timing claim | [N2 §60](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-30 | PR #426 — N2.55: a data-word reciprocal, one-TEST masks, direct guard branches and slot-index folds (Linux-only, `_optimize_operands` gate) | `0c8a475` | 11 fixed kernels 251 / 890 → 251 / 890; 14 algorithm programs 3,017 / 10,810 → 2,974 / 10,690 (−43 insns, −120 B, −1.43 % insns, −1.11 % B in `.text`); `.data` 1,742 → 1,854 B (+112 B); runtime bounds checks 2 → 2; `test_native*` 702 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (160 corpus keys, 0 mismatches); no timing claim | [N2 §59](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-30 | PR #424 — N2.54: the last `max=` loops are proven from their own bounds (Linux-only, `_optimize_operands` gate) | `7e79605` | 11 fixed kernels 251 / 890 → 251 / 890; 14 algorithm programs 3,042 / 10,886 → 3,017 / 10,810 (−25 insns, −76 B, −0.82 % insns, −0.70 % B in `.text`); `.data` stays 1,742 B; runtime bounds checks 2 → 2; `test_native*` 696 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (51 images, 0 mismatches); no timing claim | [N2 §58](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-30 | PR #422 — N2.53: four small codegen trims (Linux-only, `_optimize_operands` gate) | `6f531d2` | 11 fixed kernels 251 / 890 → 251 / 890; 14 algorithm programs 3,054 / 10,918 → 3,042 / 10,886 (−12 insns, −32 B, −0.39 % insns, −0.29 % B in `.text`); `.data` stays 1,742 B; runtime bounds checks 2 → 2; `test_native*` 691 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (51 images, 0 mismatches); no timing claim | [N2 §57](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-30 | PR #420 — N2.52: a read-only literal array stays in `.data` (Linux-only, `_optimize_operands` gate) | `e40d488` | 11 fixed kernels 251 / 890 → 251 / 890; 14 algorithm programs 3,113 / 11,190 → 3,054 / 10,918 (−59 insns, −272 B, −1.89 % insns, −2.43 % B in `.text`); `.data` stays 1,742 B; 13 read-only literal arrays in 9 programs lose their copy and frame block; runtime bounds checks 2 → 2; `test_native*` 687 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (51 images, 0 mismatches); no timing claim | [N2 §56](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-29 | PR #418 — N2.51: a loop's own test bounds its `max=` counter (Linux-only, `proven_loop_counters` / `_optimize_operands` gate) | `65bf516` | 11 fixed kernels 251 / 890 → 251 / 890; 14 algorithm programs 3,133 / 11,252 → 3,113 / 11,190 (−20 insns, −62 B, −0.64 % insns, −0.55 % B in `.text`); runtime bounds checks 2 → 2; 22 loops proven (was 16), 5 more loops drop their counter; `test_native*` 686 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (23 kernel images, 0 mismatches); no timing claim | [N2 §55](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-29 | PR #413 — N2.50: a call-free parameter stays in its ABI register and a proven loop drops its `max=` counter (Linux-only, `_make_frame` / `_optimize_operands` gate) | `7158462` | 11 fixed kernels 258 / 914 → 251 / 890 (−7 insns, −24 B); 14 algorithm programs 3,215 / 11,548 → 3,133 / 11,252 (−82 insns, −296 B, −2.55 % insns, −2.56 % bytes in `.text`); runtime bounds checks 2 → 2; 12 loops drop their counter; `test_native*` 680 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (51 images, 0 mismatches); no timing claim | [N2 §54](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-29 | PR #410 — N2.49: a literal array is one data-blob copy (`REP MOVSB`), and the Linux helpers shrink their encodings (Linux-only, `_optimize_operands` / `_optimize_constants` gate) | `10ba975` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 3,407 / 12,463 → 3,215 / 11,548 (−192 insns, −915 B, −5.64 % insns, −7.34 % B in `.text`; `.data` 726 → 1,742 B, total ELF 18,622 → 18,702 B +80 B); runtime bounds checks 2 → 2; `test_native*` 667 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (51 images, 0 mismatches); no timing claim | [N2 §53](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-29 | PR #408 — N2.48: a register-homed add/sub folds into LEA and an array store keeps its index in RCX (Linux-only, `_optimize_operands` gate) | `5ec9ddd` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 3,424 / 12,493 → 3,407 / 12,463 (−17 insns, −30 B, −0.50 % insns, −0.24 % B); runtime bounds checks 2 → 2; `test_native*` 663 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (51 images, 0 mismatches); no timing claim | [N2 §52](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-29 | PR #406 — N2.47: array contents and relational bounds join the range proof; literal arrays skip the zero fill (Linux-only, `_optimize_operands` gate) | `5c6a380` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 3,519 / 12,867 → 3,424 / 12,493 (−95 insns, −374 B, −2.70 % insns, −2.91 % B); runtime bounds checks 5 → 2; `test_native*` 660 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (0 mismatches); no timing claim | [N2 §51](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-29 | PR #403 — N2.46: the range proof bounds loop counters, iterations and guarded cases (Linux-only, `_optimize_operands` gate) | `84061c5` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 3,686 / 13,468 → 3,519 / 12,867 (−167 insns, −601 B, −4.53 % insns, −4.46 % B); runtime bounds checks 38 → 5; `test_native*` 655 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (51 images, 0 mismatches); no timing claim | [N2 §50](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-29 | PR #401 — N2.45: the range proof sees guard clauses, loop invariants and shift counts (Linux-only, `_optimize_operands` gate) | `553c5cd` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 3,919 / 14,210 → 3,686 / 13,468 (−233 insns, −742 B, −5.22 %); `test_native*` 649 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (51 images, 0 mismatches); no timing claim | [N2 §49](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-28 | PR #397 — N2.44: the Linux helpers swap their arguments with XCHG and keep the span in RBP (Linux-only) | `c6dc80d` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 3,989 / 14,392 → 3,919 / 14,210 (−70 insns, −182 B, −1.26 %); `test_native*` 649 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (51 images, 0 mismatches); no timing claim | [N2 §48](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-28 | PR #394 — N2.43: the Linux runtime helpers drop a dead frame and redundant moves (Linux-only) | `da6872d` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 4,143 / 14,756 → 3,989 / 14,392 (−154 insns, −364 B, −2.47 %); `test_native*` 644 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (51 images, 0 mismatches); no timing claim | [N2 §47](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-28 | PR #392 — N2.42: a zero-start `<for>` index is its loop counter register (Linux-only, `_optimize_operands` gate) | `f0d7f4c` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 4,187 / 14,973 → 4,143 / 14,756 bytes (−44 insns, −217 B, −1.45 %); `test_native*` 639 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (51 images, 0 mismatches); no timing claim | [N2 §46](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-28 | PR #390 — N2.41: a nested commutative operand spills the left to a scratch register (Linux-only, `_optimize_operands` gate) | `c259753` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 4,219 / 15,005 → 4,187 / 14,973 bytes (−32 insns, −32 B, −0.21 %); `test_native*` 635 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (51 images, 0 mismatches); no timing claim | [N2 §45](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-28 | PR #388 — N2.40: a zero store after the array zeroing reuses its zero RAX (Linux-only, `_optimize_operands` gate) | `ccdc333` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 4,234 / 15,035 → 4,219 / 15,005 bytes (−15 insns, −30 B, −0.20 %); `test_native*` 630 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS (857 cases); Ring3/kernel artifacts byte-identical (39 images, 0 mismatches); no timing claim | [N2 §44](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-28 | PR #385 — N2.39: a zero store reuses an RAX that is already zero (Linux-only, `_optimize_operands` gate) | `e9e68aa` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 4,262 / 15,091 → 4,234 / 15,035 bytes (−28 insns, −56 B, −0.37 %); `test_native*` 626 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §43](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-28 | PR #383 — N2.38: a computed-index array element updates in place (Linux-only, `_optimize_operands` gate) | `b202d30` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 4,287 / 15,175 → 4,262 / 15,091 bytes (−25 insns, −84 B, −0.55 %); `test_native*` 622 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §42](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-28 | PR #381 — N2.37: a slot-homed local stores a leaf register directly (Linux-only, `_optimize_operands` gate) | `6ccc9b2` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 4,291 / 15,187 → 4,287 / 15,175 bytes (−4 insns, −12 B, −0.08 %); `test_native*` 618 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §41](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-28 | PR #379 — N2.36: a slot-homed array element updates in place (Linux-only, `_optimize_operands` gate) | `3ca957b` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 4,299 / 15,215 → 4,291 / 15,187 bytes (−8 insns, −28 B, −0.18 %); `test_native*` 615 tests OK (1 skipped), `test_native_linux.py` PASS; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §40](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-28 | PR #376 — N2.35: three more u32 results skip the trailing `MOV EAX,EAX` (Linux-only, `_optimize_operands` gate) | `50d55a5` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 4,303 / 15,223 → 4,299 / 15,215 bytes (−4 insns, −8 B, −0.05 %); `test_native*` 612 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §39](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-28 | PR #374 — N2.34: a slot-homed scalar updates in place through a memory destination (Linux-only, `_optimize_operands` gate) | `efd170d` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 4,311 / 15,254 → 4,303 / 15,223 bytes (−8 insns, −31 B, −0.20 %); `test_native*` 607 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §38](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-28 | PR #372 — N2.33: an inlined call's result is computed straight into its destination home (Linux-only, `_optimize_operands` gate) | `db082da` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 4,327 / 15,302 → 4,311 / 15,254 bytes (−16 insns, −48 B, −0.31 %); `test_native*` 604 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §37](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-28 | PR #370 — N2.32: a u32 XOR, OR, AND or right shift skips the trailing `MOV EAX,EAX` (Linux-only, `_optimize_operands` gate) | `b1cf06b` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 4,336 / 15,320 → 4,327 / 15,302 bytes (−9 insns, −18 B, −0.12 %); `test_native*` 601 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §36](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-27 | PR #363 — N2.31: a `<for>` index stored just before the body is not reloaded for the body's first read of that index (Linux-only, `_optimize_operands` gate) | `e8cacb9` | 11 fixed kernels 258 / 914 → 258 / 914; 14 algorithm programs 4,092 / 15,370 → 4,081 / 15,320 bytes (−11 insns, −50 B, −0.33 %); `test_native*` 597 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §35](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-26 | PR #361 — N2.30: a shift by the literal count 1 uses the two-byte `D1 /digit` form instead of `C1 /digit ib` (Linux-only, `_optimize_operands` gate) | `455bae8` | 11 fixed kernels 258 / 916 → 258 / 914; 14 algorithm programs 4,092 / 15,377 → 4,092 / 15,370 bytes (−7 B, −0.05 %), instruction count unchanged; `test_native*` 592 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz PASS; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §34](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-26 | PR #359 — N2.29: a 64-bit `ADD/SUB r, 1` uses the one-byte shorter `INC/DEC r64` (Linux-only, `_optimize_operands` gate) | `8ee6eb2` | 11 fixed kernels 258 / 917 → 258 / 916; 14 algorithm programs 4,092 / 15,440 → 4,092 / 15,377 bytes (−63 B, −0.41 %), instruction count unchanged; `test_native*` 587 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz 857 compared match; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §33](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-26 | PR #357 — N2.28: a forwarded leaf right operand (`x * x`, `x + x`, `x - x`) operates on itself in RAX (Linux-only, `_optimize_operands` gate) | `b2b61cc` | 11 fixed kernels 266 / 917 unchanged; 14 algorithm programs 4,353 → 4,347 instructions and 15,464 → 15,440 bytes (−6 insn, −24 B, −0.16 %); `test_native*` 582 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz 857 compared match; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §32](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-26 | PR #355 — N2.27: a `JMP` whose target is the very next byte (a trailing `<halt/>`'s exit jump, relaxed to `EB 00`) is dropped (Linux-only, `_optimize_operands` gate) | `bbe07da` | 11 fixed kernels 266 / 917 unchanged; 14 algorithm programs 4,367 → 4,353 instructions and 15,492 → 15,464 bytes (−28 B, −0.18 %); `test_native*` 577 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz 857 compared match; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §31](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-26 | PR #353 — N2.26: the RAX zero accumulator, the literal-zero leaf and the helper zero sites use the 2-byte `XOR r32, r32` (Linux-only, `_optimize_operands` gate) | `a31423d` | 11 fixed kernels 266 / 918 → 266 / 917; 14 algorithm programs 15,610→15,492 bytes (−118 B, −0.76 %), instruction count unchanged; `test_native*` 573 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz 857 compared match; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §30](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-26 | PR #351 — N2.25: a zero register is `XOR r32, r32` instead of `MOV r32, 0` (Linux-only, `_optimize_operands` gate) | `053680d` | 11 fixed kernels 266 / 918 unchanged; 14 algorithm programs 15,751→15,610 bytes (−141 B, −0.90 %), instruction count unchanged; `test_native*` 568 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz 857 compared match; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §29](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-26 | PR #349 — N2.24: a literal slot write is one immediate store (Linux-only, `_optimize_operands` gate) | `8a1c70e` | 11 fixed kernels 266 / 918 unchanged; 14 algorithm programs 4,247→4,112 instructions, 15,908→15,751 bytes (−157 B, −0.99 %); `test_native*` 561 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz 857 compared match; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §28](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-26 | PR #348 — N2.23: a slot leaf operand is named by the instruction (Linux-only, `_optimize_operands` gate) | `1c57cc2` | 11 fixed kernels 260→258 instructions, 924→918 bytes; 14 algorithm programs 4,419→4,371 instructions, 16,059→15,908 bytes (−151 B, −0.94 %); `test_native*` 554 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz 857 compared match; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §27](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-26 | PR #343 — N2.22: a self xorshift `v = v ^ (v >> k)` is folded in v's own home (Linux-only, `_optimize_operands` gate) | `ef7e63b` | 11 fixed kernels 261→260 instructions, 928→924 bytes; 14 algorithm programs 4,295 / 16,059 unchanged; `test_native*` 546 tests OK (1 skipped), `test_native_linux.py` PASS, fuzz 857 compared match; Ring3/kernel artifacts byte-identical; no timing claim | [N2 §26](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-25 | PR #341 — N2.21: a literal zero loads into RAX with `XOR RAX, RAX` (Linux-only, `_optimize_operands` gate) | `90709aa` | 11 fixed kernels 261 / 928 unchanged; 14 algorithm programs 16,261→16,059 bytes (−202 B, −1.24 %); `test_native*` 538 tests OK (1 skipped), `test_native_linux.py` PASS, `test_native_fuzz.py` 857 compared match; Ring3/kernel artifacts byte-identical; no timing claim; PR-head checks 16/16 with 0 failing | [N2 §25](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-25 | PR #339 — N2.20: a 64-bit slot leaf compares against an imm32 literal in place (Linux-only, `_optimize_operands` gate); PR #338 — docs sync for #331–#337 | `71ee2ea`, `075401e` | 11 fixed kernels 261 / 928 unchanged; 14 algorithm programs 16,374→16,261 bytes (−0.69 %); `test_native*` 532 tests OK (1 skipped), `test_native_linux.py` PASS, `test_native_fuzz.py` 857 compared match; Ring3/kernel artifacts byte-identical; no timing claim; PR-head checks 16/16 with 0 failing | [N2 §24](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-25 | PR #337 — N2.19: leaf values go straight to their destination, dead copy folds onto the source home (Linux-only, `_optimize_operands` gate) | `d203ab1` | 11 fixed kernels 271→261 instructions, 960→928 bytes (−3.3 %); 14 algorithm programs 16,771→16,374 bytes; `test_native*` 525 tests OK (7 skipped), `test_native_linux.py` PASS, fuzz 857 compared match; Ring3/kernel artifacts byte-identical; no timing claim; PR-head `Validate prototype` SUCCESS | [N2 §23](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-25 | PR #336 — M5-E3: poisoned-RSP supervisor-write #PF7 retired instead of fail-stopping the shell; strict #PF error mask limited to 4/5/6/7 | `e3bbaa9` | Native UBSan tests (error matrix 0..255, bounds), ROMFS/serial/HKEX boundary tests, new `bad-pf7-super.hke` no-timer QEMU case; QEMU and UBSan run in CI, not locally | [M5_USER_BAD_PF.md](M5_USER_BAD_PF.md), [M5_USER_POISONED_SP.md](M5_USER_POISONED_SP.md) |
| 2026-12-25 | PR #335 — `examples/stdlib/math.html` (`gcd_u64`, `lcm_u64`, `isqrt_u64`, `mul_mod_u64`) + `math-app.html` demo | `8a216a2` | `tests/test_stdlib_math.py` 18 tests, module fragment on linux/kernel/user, Python oracles, Ring3 HKEX on Unicorn (1 skip); named in `LANGUAGE_HUMAN_AGENT.md` and the site M2 row | [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md) |
| 2026-12-25 | PR #334 — `htmlk explain HK202_TYPE` text mode crash fixed; two benchmark links repaired | `d09f8bc` | `tests/test_htmlk_explain.py` 19 tests (new: every prose field is `str`, every listed code renders in text and JSON); 143 Markdown files, 0 broken links | [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md) |
| 2026-12-25 | PR #333 — the fmt canonical check now covers every shipped example, including `<import>` examples and modules | `a7fcd8f` | `tests/test_htmlk_fmt.py` 27 tests (83 example files, was 64 of 78); a mis-indented import example now fails the test | [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md) |
| 2026-12-25 | PR #331 — documentation reorganization (README/STATUS/ROADMAP shortened, `docs/archive/`, `docs/templates/`, `DOCUMENTATION_GUIDE.md`); PR #291 — focused CI for homepage metadata | `f19ea5d`, `6099ef2` | Docs-only for #331; #291 routes ownership-tag-only changes to focused HTMLK CI | [DOCUMENTATION_GUIDE.md](DOCUMENTATION_GUIDE.md), [archive](archive/STATUS_HISTORY.md) |
| 2026-12-24 | PR #329 — N2.18: a leaf `<let>` loads straight into its register home (Linux-only, `_optimize_operands` gate) | `fe21c24` | 11 fixed kernels 288→279 instructions, 987→960 bytes (−2.7%); `test_native*` 511 tests OK (1 skipped), `test_native_linux.py` PASS, `test_native_fuzz.py` match; Ring3/kernel artifacts byte-identical; no timing claim; PR-head `Validate prototype` `51537702015` SUCCESS | [N2 §22](N2_NATIVE_BACKEND.md), [PERFORMANCE](PERFORMANCE.md), [archive §PR #328–#329](archive/STATUS_HISTORY.md) |
| 2026-12-24 | PR #328 — `sort_u64_inplace` added to `examples/stdlib/array.html`; PR #330 — `xmas-sort-app.html` example | `0d02f7b`, `c416230` | #328: `SortTests` in `tests/test_stdlib_array.py` (17 tests), export list named in `LANGUAGE_HUMAN_AGENT.md`, PR-head `Validate prototype` `51530657290` SUCCESS. #330: 27-line input-free demo, `htmlk.py fmt --check` clean, native and C paths print the same output, PR-head `Validate prototype` `51581067873` SUCCESS | [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md), [archive §PR #328–#329](archive/STATUS_HISTORY.md), [archive §PR #330](archive/STATUS_HISTORY.md) |
| 2026-12-22 | PR #323–#326: docs sync (#323 `81b27c0`), Linux array helpers (`array.html`, #324 `bcb87cc`), N2.17 loop-byte optimizations (#325 `acb4d36`), `bits64.html` helpers (#326 `de20269`) | see Change | PR-head/merged-main `Validate prototype` runs recorded in the archived section; N2.17 adds `PERFORMANCE.md` N2.17 | [archive §PR #323–#326](archive/STATUS_HISTORY.md), [PERFORMANCE](PERFORMANCE.md) |
| 2026-12-22 | PR #320–#322: docs sync (#320 `4f94f99`), Linux `<input ok="flag">` (#321 `6aa8c67`), Linux text stdlib (#322 `eaa33c0`) | see Change | PR-head and merged-main CI recorded; Linux-only features | [archive §PR #320–#322](archive/STATUS_HISTORY.md) |
| 2026-12-20 | PR #317–#319: fresh benchmarks (#317 `4ee7f42`), void early `<return/>` + Linux `<halt code>` + `<print stream="stderr">` (#318 `af9a5b6`), `<read arg="k">` (#319 `c9e4a46`) | see Change | Byte-identical C/N2 (and browser for void early return); Linux-only ones documented as local host tests | [archive §PR #317–#319](archive/STATUS_HISTORY.md) |
| 2026-12-20 | PR #315–#316: docs sync and `compiler/value_types.py` split | `7bb038d`, `a7954ca` | Main CI `50655519203` SUCCESS on `a7954ca` | [archive §PR #315–#316](archive/STATUS_HISTORY.md) |
| 2026-12-19/20 | PR #296–#314: site discovery, Linux input/text/bytes, N2 I/O buffering, large arrays, bounded recursion, grammar cap 32 KiB, `void` functions, signed indexes | see archive | Merge table with SHAs and CI in the archived section | [archive §PR #296–#314](archive/STATUS_HISTORY.md) |
| 2026-12-17 | M5 process creation/child wait/Ring3 IPC (#274 `c027e4d`), per-task x87/SSE and FS/GS context (#275 `22f2496`), dual-HKEX lifecycle hardening (#294 `2e9f97a`) | see Change | `Validate prototype` `50013421050` SUCCESS (1,354 tests) on `2e9f97a` | [archive](archive/STATUS_HISTORY.md), [M5_DUAL_HKEX.md](M5_DUAL_HKEX.md) |
| 2026-12-13–17 | M2 diagnostics/brief/five-language pilot (#223 `dda2860`), structs/nesting/equality/whole values (#205, #215, #252, #258, #264, #268, #277, #288) | see archive | PR and merged-main CI recorded per change | [archive](archive/STATUS_HISTORY.md) |

Older deliveries (M1–M5-A/B/C1/D1 and every earlier M2 slice) are in the
[status history archive](archive/STATUS_HISTORY.md).

## Release gates pinned by tests

The five published release-gate headings below are pinned by
`tests/test_m2_release_status.py` so they cannot regress to "pending". Their
long descriptions moved to the [status history archive](archive/STATUS_HISTORY.md).

## M2-UX3 nonkernel `<program><main>` source syntax (merged PR #107; native QEMU + CI PASS)

`<program><main>` outer syntax for Linux and Ring3; the kernel target refuses
the alias. Details: [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md),
[archive](archive/STATUS_HISTORY.md).

## M2-UX4 GitHub Pages local source editor (PR #108 merged; public Chromium verified)

The M5 Live local editor downloads edited HTML bytes, shows UTF-8 limits and
uses the native ISO path. Details: [M2_WEB_EDITOR.md](M2_WEB_EDITOR.md),
[archive](archive/STATUS_HISTORY.md).

## M2-UX5 typed compiler-backed editor LSP (PR #109 merged; actual LSP subprocess + CI PASS)

Bounded JSON-RPC LSP stdio adapter reusing the canonical typed compiler.
Details: [M2_LANGUAGE_LSP.md](M2_LANGUAGE_LSP.md),
[archive](archive/STATUS_HISTORY.md).

## M5 Web-D real early BIOS/COM1 capture and replay (PR #110 merged; public Chromium verified)

Real early BIOS VGA and COM1 capture with bounded replay and ISO-matched HTML
source. Details: [M5_WEB_BOOT_JOURNAL.md](M5_WEB_BOOT_JOURNAL.md),
[archive](archive/STATUS_HISTORY.md).

## M2-UX6 compiler-derived public grammar reference (PR #111 merged; public schema+browser verified)

A JSON grammar reference generated from the compiler tables and a read-only
browser guide. Details: [M2_PUBLIC_LANGUAGE_GRAMMAR.md](M2_PUBLIC_LANGUAGE_GRAMMAR.md),
[archive](archive/STATUS_HISTORY.md).

## How to update this page

1. Copy the one-row template or the full record shape from
   [templates/STATUS_CHANGE.md](templates/STATUS_CHANGE.md).
2. Update the one owner for the fact (see
   [DOCUMENTATION_GUIDE.md](DOCUMENTATION_GUIDE.md)); do not duplicate CI logs
   across several documents.
3. Keep old wording as evidence: move it to
   [archive/STATUS_HISTORY.md](archive/STATUS_HISTORY.md) before shortening.
4. Run `python3 scripts/check_docs.py`, `python3 scripts/roadmap.py --check`
   and `python3 scripts/agent_feature_map.py validate`.
