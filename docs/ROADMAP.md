# HTML Kernel OS — development roadmap / 개발 로드맵

**Audience:** human contributors, beginner programmers, coding agents, reviewers.
**Project goal:** express increasingly capable **native OS/kernel logic** in an HTML-like systems language, while retaining a reproducible boot chain and honest execution evidence.

> **한국어 요약:** `kernel.html → C → x86-64 커널 이미지 → 실제 QEMU BIOS 부팅`이 로컬 및 GitHub CI에서 검증됐어(M1). M2의 핵심 변수·타입·제어 흐름·함수·배열을 QEMU에서 검증했고, **M3의 제한된 메모리·예외 처리 QEMU 완료 기준도 통과했어.** **M4의 제한된 단일 CPU Ring3 선점·오류 격리까지 실제 QEMU에서 입증**했고, 현재 목표는 **M5 사용자 환경의 오류·타임아웃·수명주기 안전성 검증**이야. M6 실기기 검증은 아직 별도 단계로 남아 있어. 실제 커널 부팅은 첫 성취로 검증됐고, **브라우저 체험도 한 Chromium 환경에서 동작을 확인**했어. Linux 사용자 프로그램의 최초 실행 경로는 구현·CI 검증됐고, 실제 PC 부팅은 추후 목표야. 브라우저 UI 시뮬레이션은 커널 부팅 증거가 아니야. 구체적인 병행 계획은 [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md)를 참고해.

## How to read this / 읽는 방법

- **Milestone ID `M0`…`M6`** is stable: use it in Issues, PRs, commits, checkpoints, and agent reports.
- **Acceptance gate** is the only definition of completion. A document, stub, generated object, or passing unit test alone cannot satisfy a boot/hardware gate.
- **Dependencies** are prerequisites, not permission to claim they passed. Implementation can be explored in parallel on separate branches; completing a later milestone still requires its prerequisites.
- **Current truth** lives in [STATUS.md](STATUS.md), actual source/tests, and GitHub CI. The roadmap describes goals and requirements; it is **not** an implementation scoreboard.
- Work on the **nearest unmet, unblocked milestone**, except for a confirmed high-priority correctness/security/privacy issue. Separate exploratory design from verified implementation.
- Each task needs a measurable outcome, a negative test/failure case, and explicit NOT RUN evidence classes. See [VALIDATION.md](VALIDATION.md).

## Founder interview Q1–Q20 and parallel delivery plan

The completed [founder interview](INTERVIEW_DECISIONS.md) confirms **D + E** success criteria: prove actual source-derived kernel boot first, then expand real HTML-language kernel functions and practical use; adjust later gates only with observed evidence. The [implementation plan](IMPLEMENTATION_PLAN.md) maps work into **P0–P5 execution slices**: language-core reliability, M1 boot, minimal Linux userspace target, language usability, browser/Windows demos, and existing M3–M6 kernel capabilities. **P-slices are planning workstreams, not replacement M-milestones or shipped features.**

M1 QEMU BIOS boot and one Chromium browser boot are verified; the M2 **core boot-integrated programming subset is verified** (see STATUS), with M3 and bounded M4 QEMU acceptance already evidenced (see STATUS). M5 is the **current suggested milestone**, focused on strengthening the real UART/ROMFS/loaded-user runtime after its narrow command→file→execution proof; Linux-native compilation is now verified for the existing language subset; Linux OS/distribution support remains a separate, unimplemented goal. Continue developing reusable compiler semantics and target-specific execution support. Any website/browser UI simulation must be labeled separately from real boot emulation.

## Current milestone selection

The marker `— NEXT` is a **planning recommendation**, not an authoritative
completion flag. Verified progress, evidence and limits live in
[STATUS.md](STATUS.md), not in this section.

| Milestone | Planning state | Where the verified evidence lives |
| --- | --- | --- |
| M0–M3 | Bounded documented native QEMU gates passed (not a general-purpose maturity certification) | [STATUS.md](STATUS.md) |
| M4 | Bounded single-vCPU gate passed; no SMP, arbitrary process API or production isolation claim | [STATUS.md](STATUS.md) |
| M5 — NEXT | Bounded runtime hardening in progress; opt-in experiments only, more fault-injection/security review remains before broader maturity | [STATUS.md](STATUS.md) |
| M6 | Read-only-first real hardware acceptance remains **NOT RUN**; do not infer physical device compatibility from BIOS QEMU or browser v86 boot | [STATUS.md](STATUS.md) |

Reconcile the planning marker on new merges rather than leaving agents on
historical workstreams.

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
- References: [CODEMAP](../CODEMAP.md), [STATUS](STATUS.md).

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

**Goal:** a typed, bounded systems language with readable HTML-like syntax and
actionable diagnostics on every supported target. See
[LANGUAGE_DESIGN.md](LANGUAGE_DESIGN.md),
[LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md),
[M2_LANGUAGE_CONTRACT.md](M2_LANGUAGE_CONTRACT.md) and
[TARGET_PARITY.md](TARGET_PARITY.md).

1. Write a versioned [language design](LANGUAGE_DESIGN.md): grammar, nesting, attributes, names, expressions, whitespace, entities, Unicode, errors, versioning.
2. Implement a typed AST/semantic validation (no silent HTML browser error-recovery); accept/reject fixtures before native codegen.
3. Implement a minimal **documented** set of variables/constants, integer types, arithmetic, boolean conditions, bounded loops and functions; distinguish `safe` and explicit `unsafe` operations.
4. Add actionable errors with filename, line/column, invalid construct and suggestion.
5. Validate five beginner exercises, error paths and kernel/boot integration using the M1 harness.
6. Compare readability with Python based on real examples; do **not** claim "Python-level ease" without measured user tasks.
7. Set up fair, correctness-checked **C++/Rust native baseline comparisons** once representative CPU/memory constructs run; see [PERFORMANCE.md](PERFORMANCE.md). Do not claim speed parity from a generated object or QEMU boot alone.

**Gate:** every supported construct has a formal example, diagnostics, positive/negative tests and observed native execution through the M1 image.
**Not included:** pretending the language is standard HTML, automatic pointer safety without a proof, full Python compatibility, unplanned dynamic runtime/GC.

**Verified M2 slices:** typed variables, functions, arrays, `bool`, structs
(including nesting, equality and whole values on every backend), `elseif`,
`switch`, modules, stdlib, CLI (`check/build/run/fmt/explain/starters/new`),
LSP, browser compiler and diagnostics are recorded in [STATUS.md](STATUS.md).
The complete M2-UX1–M2-UX28 delivery log and per-PR CI records are preserved
in [the roadmap delivery log](archive/ROADMAP_HISTORY.md) and the
[status history archive](archive/STATUS_HISTORY.md). Still open: real human
usability evaluation and fair C++/Rust benchmark results.

**M2 release gates pinned by tests:**

**M2-UX3 application source naming (merged PR #107):** outer `<program><main>` syntax for Linux and Ring3; the kernel target refuses the alias. See [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md).

**M2-UX4 GitHub Pages source authoring (merged PR #108):** browser-only editor for exact edited HTML bytes and the native ISO path. See [M2_WEB_EDITOR.md](M2_WEB_EDITOR.md).

**M2-UX5 compiler-backed language server (merged PR #109):** bounded JSON-RPC LSP stdio adapter over the canonical typed compiler. See [M2_LANGUAGE_LSP.md](M2_LANGUAGE_LSP.md).

**M2-UX6 publicly discoverable grammar (merged PR #111):** JSON reference generated from the compiler tables and a read-only browser guide. See [M2_PUBLIC_LANGUAGE_GRAMMAR.md](M2_PUBLIC_LANGUAGE_GRAMMAR.md).

### M3 — memory + interrupts

- Receive and validate boot memory map; implement bounded allocation and mapping; preserve kernel reserved regions.
- Define safe default primitives so ordinary user code cannot arbitrarily map physical memory; require explicit privileged operations.
- Add interrupt/exception handlers, logging and controlled fault tests. Do not mistake serial/debugcon output for full device support.
- **Gate:** repeatable mapping/allocation and fault-recovery evidence in QEMU with negative tests for invalid mappings and resource exhaustion.

**Delivered bounded slices (opt-in):** Limine memory-map/HHDM bootstrap
([M3_MEMORY_BOOTSTRAP.md](M3_MEMORY_BOOTSTRAP.md)), framebuffer console
([M3_FRAMEBUFFER_CONSOLE.md](M3_FRAMEBUFFER_CONSOLE.md)), fail-stop CPU
exception IDT ([M3_EXCEPTION_IDT.md](M3_EXCEPTION_IDT.md)), private CR3 paging
([M3_PRIVATE_PAGING.md](M3_PRIVATE_PAGING.md)), owned-frame recoverable #PF
([M3_FAULT_RECOVERY.md](M3_FAULT_RECOVERY.md)), TSS/IST stacks
([M3_TSS_IST.md](M3_TSS_IST.md)), multi-page maps
([M3_MULTIPAGE.md](M3_MULTIPAGE.md)), bounded kernel heap
([M3_KERNEL_HEAP.md](M3_KERNEL_HEAP.md)) and kernel virtual heap window
([M3_KERNEL_HEAP_VM.md](M3_KERNEL_HEAP_VM.md)). M3 bounded QEMU acceptance
passed on PR #47 (`7bfa7a1`); details and CI runs are in the
[status archive](archive/STATUS_HISTORY.md). General-purpose VM heap, broad
page-fault policies, hardware IRQs/timers, SMP, cross-task lifetime ownership
and physical hardware remain unimplemented.

### M4 — tasks + boundaries

- Define a small task/process model and scheduler; establish calling convention, syscall or message boundary, and ownership rules.
- Enforce user-space vs kernel-space memory isolation; handle crashes/timeouts without corrupting other tasks.
- **Gate:** two independent tasks make observable progress and forbidden user-memory access fails safely in QEMU.

**Delivered bounded slices (opt-in, single-vCPU QEMU):** cooperative kernel
tasks ([M4_TASKS.md](M4_TASKS.md)), legacy PIT/PIC IRQ pacing
([M4_PIT_IRQ.md](M4_PIT_IRQ.md)), x2APIC timer preemption
([M4_X2APIC_PREEMPT.md](M4_X2APIC_PREEMPT.md)), genuine CPL3 + `int 0x80`
([M4_RING3_C1.md](M4_RING3_C1.md)), two-CR3 fault containment
([M4_FAULT_ISOLATION.md](M4_FAULT_ISOLATION.md)) and CPL3 preemption with a
surviving user fault ([M4_RING3_PREEMPT.md](M4_RING3_PREEMPT.md)). The bounded
M4-D gate is evidenced; general-purpose syscalls, untrusted task loading,
robust SIMD/FS/GS/SMP and hardware remain OPEN.

### M5 — minimally useful OS

- Prioritize an input/output terminal and deterministic RAM-backed or embedded filesystem before broad hardware drivers.
- Add a simple user program loader, error reporting and minimal command interaction.
- **Gate:** boot the image, enter a command, read an embedded file, execute a separate program, and report controlled invalid-input behavior.
- **Defer:** browser, Wi-Fi/GPU/USB stacks, multiplayer, installers, gaming support, production-grade disk write operations.

**Delivered bounded slices (opt-in):** read-only ROMFS
([M5_ROMFS.md](M5_ROMFS.md)), real COM1 console and file commands
([M5_SERIAL_CONSOLE.md](M5_SERIAL_CONSOLE.md)), standalone Ring3 user program
([M5_USER_LOADER.md](M5_USER_LOADER.md)), interactive UART `run`
([M5_INTERACTIVE_RUN.md](M5_INTERACTIVE_RUN.md)), guarded fault recovery
([M5_USER_FAULT_RECOVERY.md](M5_USER_FAULT_RECOVERY.md)), x2APIC user timeout
([M5_USER_TIMEOUT.md](M5_USER_TIMEOUT.md)), HTML-authored Ring3 user programs
([M5_HTML_USER_PROGRAM.md](M5_HTML_USER_PROGRAM.md)), dual-HKEX process
creation and Ring3 IPC ([M5_DUAL_HKEX.md](M5_DUAL_HKEX.md)) plus the
fault/timeout/context variants linked from [docs/README.md](README.md). The
narrow command→file→user-program→controlled-invalid-input QEMU proof is met,
**not** general OS process/fault safety or physical hardware.

**M5 Web-D real BIOS-first guest boot journal (merged PR #110):** actual VGA and UART event handlers before starting the virtual CPU, bounded replay/scrub and ISO-matched HTML source. Evidence: [M5_WEB_BOOT_JOURNAL.md](M5_WEB_BOOT_JOURNAL.md).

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
| **Performance** | Native AOT execution without a mandatory browser/VM; use [PERFORMANCE.md](PERFORMANCE.md) for fair C++/Rust baselines, runtime overhead, code size and regression evidence; no unsupported speed claims |
| **Integration / release** | Reproducible builds, deterministic artifacts, public-safe agent identity, no unapproved Pages/release deployment |

## Risk register and stopping conditions

See [PROJECT_RISKS.md](PROJECT_RISKS.md) for severity, prevention and observable evidence. The most immediate architectural blockers are **boot integration (R1)**, **custom HTML parser semantics (R2)**, and **language usability vs unsafe low-level capabilities (R3)**.

**Do not promote a milestone if:** boot is simulated by a webpage, the artifact cannot be reconstructed, tests are reduced to pass, an unknown parser construct is silently accepted, external source cannot be verified, or real-hardware claims lack observed evidence.

## Using the roadmap in GitHub Issues / for agents

- Use `python3 scripts/roadmap.py --check` to validate the table or `python3 scripts/roadmap.py --json` to get a **read-only structured plan** for an agent. Neither command claims completion or locks a task.
- Open an Issue using the [roadmap task template](../.github/ISSUE_TEMPLATE/roadmap-task.md).
- Use one milestone ID, define observable outcome, dependencies, source/test files and evidence class.
- Agents read [AGENTS.md](../AGENTS.md) → this roadmap → [CODEMAP.md](../CODEMAP.md) → relevant source/tests; check current PR overlaps before writes.
- On completion reference exact revision/PR, tests and unrun checks; update **STATUS**, not this document, to record measured progress.
- For language semantics that change compatibility or memory safety, record an explicit **proposed** decision in [DECISIONS.md](DECISIONS.md) before treating it as confirmed.
- Use [templates/DELIVERY_RECORD.md](templates/DELIVERY_RECORD.md) for the short STATUS/ROADMAP sync and [templates/DOCUMENTATION_PLAN.md](templates/DOCUMENTATION_PLAN.md) before reorganizing documents.

## References

- [OSDev Getting Started](https://wiki.osdev.org/Getting_Started) — OS development prerequisites and prioritization
- [OSDev Limine Bare Bones](https://wiki.osdev.org/Limine_Bare_Bones) — native 64-bit first boot path
- [WHATWG HTML parsing](https://html.spec.whatwg.org/multipage/parsing.html) — HTML parser semantics are not a kernel execution model

## Delivery history

The pre-reorganization roadmap — every M2-UX, M3, M4, M5 and M5-Web delivery
narrative, dated snapshot and PR record from the original `docs/ROADMAP.md` —
is preserved verbatim in
[archive/ROADMAP_HISTORY.md](archive/ROADMAP_HISTORY.md). Exact CI runs,
SHAs and measurements live in
[archive/STATUS_HISTORY.md](archive/STATUS_HISTORY.md). See
[DOCUMENTATION_GUIDE.md](DOCUMENTATION_GUIDE.md) for how to add a delivery
record without expanding this roadmap.
