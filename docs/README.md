# HTML Kernel OS — documentation map

Use this page to find the **one document that owns the fact you need**.
Newcomers start with [README.md](../README.md); AI agents start with
[AGENTS.md](../AGENTS.md) and [CODEMAP.md](../CODEMAP.md). Before editing any
document, read [DOCUMENTATION_GUIDE.md](DOCUMENTATION_GUIDE.md) and use the
matching template under [templates/](templates/).

The long feature-by-feature narratives that used to live in `README.md`,
`docs/STATUS.md` and `docs/ROADMAP.md` are preserved as dated snapshots under
[archive/](archive/README.md). Archives are evidence, not current truth.

## Questions → canonical owner

| Question | Canonical document |
| --- | --- |
| What is HTML Kernel OS and how do I try it in 60 seconds? | [README.md](../README.md) |
| What is actually implemented and verified, with which evidence? | [STATUS.md](STATUS.md) (full history: [archive/STATUS_HISTORY.md](archive/STATUS_HISTORY.md)) |
| What is planned next, with pass/fail gates? | [ROADMAP.md](ROADMAP.md) · [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) |
| Which language features work on Linux, Kernel, Ring3 and Browser? | [TARGET_PARITY.md](TARGET_PARITY.md) |
| How do I write, check, format, explain and build a program? | [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md) |
| Which source forms compile and which are rejected with what code? | [M2_LANGUAGE_CONTRACT.md](M2_LANGUAGE_CONTRACT.md) · [M2_SYNTAX_BOUNDARY.md](M2_SYNTAX_BOUNDARY.md) |
| Why is the language designed this way, and how does it compare with Python? | [LANGUAGE_DESIGN.md](LANGUAGE_DESIGN.md) |
| What is the architecture, and what are its explicit limits? | [ARCHITECTURE.md](ARCHITECTURE.md) |
| What has been decided versus only proposed? | [DECISIONS.md](DECISIONS.md) · [INTERVIEW_DECISIONS.md](INTERVIEW_DECISIONS.md) |
| What counts as source, CI, QEMU, browser or physical evidence? | [VALIDATION.md](VALIDATION.md) |
| What are the known risks, assumptions and open hazards? | [PROJECT_RISKS.md](PROJECT_RISKS.md) |
| What performance is the project aiming for and what was measured? | [PERFORMANCE.md](PERFORMANCE.md) |
| Where does a behavior live in code and tests? | [CODEMAP.md](../CODEMAP.md) |
| How must an AI agent or contributor behave in this repository? | [AGENTS.md](../AGENTS.md) · [AGENT_GOVERNANCE.md](AGENT_GOVERNANCE.md) · [AGENT_WORK_QUEUE.md](AGENT_WORK_QUEUE.md) |
| How are AI commits credited safely? | [AGENT_COMMIT_IDENTITY.md](AGENT_COMMIT_IDENTITY.md) |
| Where are durable non-secret agent lessons kept? | [AGENT_MEMORY.md](AGENT_MEMORY.md) |
| Which tests guard which feature? | [agent-evals/README.md](../agent-evals/README.md) |
| How is Issue #104's M2-UX4 usability evidence defined and measured (NOT RUN)? | [M2_USABILITY_EVAL_PROTOCOL.md](M2_USABILITY_EVAL_PROTOCOL.md) |
| How is this documentation maintained? | [DOCUMENTATION_GUIDE.md](DOCUMENTATION_GUIDE.md) · [templates/](templates/STATUS_CHANGE.md) · [archive/README.md](archive/README.md) |

## Start here

- [Project README](../README.md) — what it is, one first program, at-a-glance state, where to go next.
- [Algorithm examples](../examples/algorithms/README.md) — deterministic Linux examples (Fibonacci, Rule 30, xoshiro256**, Monte Carlo pi, CRC-32, sort/search, bitset sieve, graph BFS and more) with reference results and reproduction checks.
- [Agent contract](../AGENTS.md) — scope, verified-state rules, safety rules and the intent router for AI agents.
- [Code map](../CODEMAP.md) — which source files and tests own which question.
- [Validation and evidence classes](VALIDATION.md) — source tests, object compilation, CI, QEMU boot, browser boot and physical hardware are separate claims.
- [Documentation guide](DOCUMENTATION_GUIDE.md) — document types, owners, wording rules, archive procedure and contract checks.
- [Templates](templates/STATUS_CHANGE.md) — status row, delivery record, documentation plan and change plan.
- [Archive register](archive/README.md) — historical snapshots and their current owners.

## Current truth and planning

| Document | What it owns |
| --- | --- |
| [STATUS.md](STATUS.md) | Current state dashboard (M0–M6, N2–N4), capability matrix, evidence classes, contract-pinned release headings and latest verified deliveries. |
| [ROADMAP.md](ROADMAP.md) | M0–M6 definitions and acceptance gates, `— NEXT` marker (M5), always-on workstreams, stopping conditions and agent workflow. |
| [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) | The 2026-11-22 Korean execution plan (P0–P5 workstreams) derived from the founder interview. |
| [TARGET_PARITY.md](TARGET_PARITY.md) | Feature × target matrix (Linux / Kernel / Ring3 / Browser) re-derived by `tests/test_target_parity.py`. |
| [VALIDATION.md](VALIDATION.md) | Evidence classes, proof commands and what must not be inferred from each class. |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Compiler pipeline, boot chain, memory/task boundaries and limitations. |
| [DECISIONS.md](DECISIONS.md) | Confirmed decisions and unapproved proposals without inventing approval. |
| [INTERVIEW_DECISIONS.md](INTERVIEW_DECISIONS.md) | Founder interview Q1–Q20 answers, including deferred choices. |
| [PROJECT_RISKS.md](PROJECT_RISKS.md) | Assumptions, hazards and unknowns with their prevention and evidence. |
| [PERFORMANCE.md](PERFORMANCE.md) | C++/Rust-class performance goal, fair benchmarking rules, fixed-kernel and whole-program measurements through N2.83, the #502 ENTER-prologue revert baseline, N2.70's hot-path trims, N2.71's register-resident `<read mode="word">` scanner, N2.72's one-index memory-operand read-modify-write for static `.bss` word arrays, N2.73's redundant shift-count mask elision on bounded `u64` shifts, N2.74's branchless bit-tested counter/accumulator increments, N2.75's absolute-addressed static `.bss` word indexing plus one-uop shift-base literal, N2.76's loop-counter register sharing for disjoint nested `<let>`s, N2.77's range-decided unsigned branch pruning, N2.78's destination-form nested leaf chains and indexed frame word read-modify-write, N2.79's loop-versioned array bounds guards for bounded leaf loops, N2.80's `read_word` fast-path scanner for Linux word reads, N2.81's non-zero `<for>` index counter aliasing and in-place magic-mod-zero compare, N2.82's `read_line` fast-path scanner for Linux line reads and N2.83's RCX-homed bounded-shift counter scalar for `sieve` (single-VM timing with their recorded size effects), the #503 sieve workload fixture, the tiny-cpu interpreter workload fixture, the harness's child peak RSS (`peak_rss`, KiB, from untimed `/proc` `VmHWM` probes) and HTMLK compile-time (`compile_ns`) fields with report schema 2 (#544), and the N2.70–N2.75 cumulative measurement (`a041e14` → `073c723`: fizzbuzz / bytes-upper-loop / wordcount / sieve ratios plus the run's `.text`/`.data` cost, one VM, no GCC reference). |

## Language, CLI and browser compiler (M2)

| Document | What it owns |
| --- | --- |
| [LANGUAGE_DESIGN.md](LANGUAGE_DESIGN.md) | Readable-syntax goals, proposed syntax, Python-ease comparison protocol. |
| [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md) | The main language guide for humans and agents: first program, CLI (`htmlk check/build/run/fmt/explain/starters/new/bundle`), diagnostics, `--native`, modules, stdlib, structs, LSP and limits. |
| [M2_LANGUAGE_CONTRACT.md](M2_LANGUAGE_CONTRACT.md) | Implemented M2 subset: accepted tags, types, attributes and limits. |
| [M2_SYNTAX_BOUNDARY.md](M2_SYNTAX_BOUNDARY.md) | Which source forms compile and which are rejected with what diagnostic. |
| [M2_LANGUAGE_ERGONOMICS.md](M2_LANGUAGE_ERGONOMICS.md) | M2-UX11 bounded ergonomics and measured language design. |
| [M2_LANGUAGE_LSP.md](M2_LANGUAGE_LSP.md) | M2-UX5 bounded stdio Language Server Protocol and canonical diagnostics. |
| [M2_PUBLIC_LANGUAGE_GRAMMAR.md](M2_PUBLIC_LANGUAGE_GRAMMAR.md) | M2-UX6 compiler-generated public tag/attribute reference. |
| [M2_LIBRARY_BUNDLE.md](M2_LIBRARY_BUNDLE.md) | M2-UX10-A explicit source-library composition into one document. |
| [M2_STATIC_BOUNDS.md](M2_STATIC_BOUNDS.md) | M2-UX14/U15 branch-sensitive work bounds and literal index checks. |
| [M2_BRANCH_CHAINS.md](M2_BRANCH_CHAINS.md) | M2-UX20 flat `<elseif>` / `<elif>` chains. |
| [M2_SWITCH_STRUCTS.md](M2_SWITCH_STRUCTS.md) | M2-UX21 `<switch>` and struct members. |
| [M2_CONTRACT_BOUNDARY.md](M2_CONTRACT_BOUNDARY.md) | Blood-inspired design boundary: bool dispatch, reference aliasing and a proposed minimal runtime `requires`/`ensures` contract (proposal, not implemented). |
| [M2_NESTED_STRUCTS.md](M2_NESTED_STRUCTS.md) | M2-UX24/U25 nested value structs and whole nested member values. |
| [M2_STRUCT_EQUALITY.md](M2_STRUCT_EQUALITY.md) | M2-UX26 struct equality and struct values wherever the language takes one. |
| [M2_FUNCTION_EVAL.md](M2_FUNCTION_EVAL.md) | M2-UX12 executable human/agent comparison foundation. |
| [M2_MODEL_TRIALS.md](M2_MODEL_TRIALS.md) | M2-UX13 bounded model trial runner. |
| [M2_BROWSER_COMPILER_C.md](M2_BROWSER_COMPILER_C.md) | M2-UX7-A real Python HTMLK compiler in browser WebAssembly (Pyodide). |
| [M2_BROWSER_HKEX.md](M2_BROWSER_HKEX.md) | M2-UX7-C/D/E in-browser HTMLK → x86-64 HKEX, verified listing and guest execution. |
| [M2_TCC_NATIVE_PROOF.md](M2_TCC_NATIVE_PROOF.md) | M2-UX7-B1 experimental TinyCC HKEX backend with byte-exact HTML proof. |
| [M2_WEB_EDITOR.md](M2_WEB_EDITOR.md) | M2-UX4 (browser editor, PR #108) local HTMLK source authoring in M5 Live. |
| [M2_USABILITY_EVAL_PROTOCOL.md](M2_USABILITY_EVAL_PROTOCOL.md) | Issue #104 M2-UX4 (usability evidence, **NOT RUN**): five-task protocol, identical HTMLK/Python baseline rules, metrics and deterministic verifier. |
| [AGENT_LANGUAGE_COMPARISON.md](AGENT_LANGUAGE_COMPARISON.md) | Near-limit diagnostics, `describe --brief` and the five-language model comparison pilot (with all limitations). |
| [RESEARCH_IMPROVEMENTS_20261213.md](RESEARCH_IMPROVEMENTS_20261213.md) | External research that informed the next improvements and the published-site check. |

### Naming note: `M2-UX4`

Two different things are called `M2-UX4`. The merged PR #108 browser source
editor is documented as `M2-UX4` in [M2_WEB_EDITOR.md](M2_WEB_EDITOR.md),
[STATUS.md](STATUS.md) and [ROADMAP.md](ROADMAP.md); this map writes it
**M2-UX4 (browser editor, PR #108)**. The Issue #104 gate, `M2-UX4 — real
usability evidence`, is **NOT RUN**: matched human and blinded coding-agent
sessions following
[M2_USABILITY_EVAL_PROTOCOL.md](M2_USABILITY_EVAL_PROTOCOL.md) have not been
recorded yet, and neither the shipped editor nor the deterministic verifier in
`scripts/eval_ux_tasks.py` is a substitute for those sessions.

## Kernel M3 — memory and interrupts (opt-in bounded slices)

- [M3_MEMORY_BOOTSTRAP.md](M3_MEMORY_BOOTSTRAP.md) — Limine memory map/HHDM and bounded physical-page bootstrap.
- [M3_FRAMEBUFFER_CONSOLE.md](M3_FRAMEBUFFER_CONSOLE.md) — native framebuffer text console.
- [M3_EXCEPTION_IDT.md](M3_EXCEPTION_IDT.md) — fail-stop CPU exception IDT prototype.
- [M3_PRIVATE_PAGING.md](M3_PRIVATE_PAGING.md) — private CR3 4KiB virtual map/unmap proof.
- [M3_FAULT_RECOVERY.md](M3_FAULT_RECOVERY.md) — owned physical frames and one-shot recoverable page fault.
- [M3_TSS_IST.md](M3_TSS_IST.md) — TSS and dedicated IST fault stacks for #DF/#PF.
- [M3_MULTIPAGE.md](M3_MULTIPAGE.md) — bounded multi-page 4KiB mappings and reclaimed frames.
- [M3_KERNEL_HEAP.md](M3_KERNEL_HEAP.md) — bounded kernel heap over owned 4KiB frames.
- [M3_KERNEL_HEAP_VM.md](M3_KERNEL_HEAP_VM.md) — kernel heap over a bounded kernel virtual window.

## Kernel M4 — tasks and privilege separation (bounded single-vCPU QEMU)

- [M4_TASKS.md](M4_TASKS.md) — cooperative kernel task contexts and checked lifecycle.
- [M4_PIT_IRQ.md](M4_PIT_IRQ.md) — real legacy 8254 PIT/PIC IRQ0 pacing.
- [M4_X2APIC_PREEMPT.md](M4_X2APIC_PREEMPT.md) — x2APIC timer preemption of non-yielding ring-0 tasks.
- [M4_RING3_C1.md](M4_RING3_C1.md) — genuine CPL3 execution and `int 0x80` syscalls.
- [M4_FAULT_ISOLATION.md](M4_FAULT_ISOLATION.md) — two-CR3 user fault containment.
- [M4_RING3_PREEMPT.md](M4_RING3_PREEMPT.md) — CPL3 timer preemption and surviving user fault.

## M5 — minimal operating environment

### ROMFS, console and interactive execution

- [M5_ROMFS.md](M5_ROMFS.md) — bounded read-only embedded filesystem.
- [M5_SERIAL_CONSOLE.md](M5_SERIAL_CONSOLE.md) — real COM1 UART console and read-only file commands.
- [M5_INTERACTIVE_RUN.md](M5_INTERACTIVE_RUN.md) — UART `run` command launching ROMFS user code in Ring3.
- [M5_USER_LOADER.md](M5_USER_LOADER.md) — ROMFS-backed standalone HKEX user executable.
- [M5_DUAL_HKEX.md](M5_DUAL_HKEX.md) — two independently loaded user programs, process creation, wait/cancel and Ring3 IPC.
- [M5_PROCESS_LIFECYCLE_STRESS.md](M5_PROCESS_LIFECYCLE_STRESS.md) — interleaved Ring3 lifecycle and reclamation stress regression.

### HTML-authored Ring3 user programs

- [M5_HTML_USER_PROGRAM.md](M5_HTML_USER_PROGRAM.md) — HTML source compiles to a separate native Ring3 HKEX.
- [M5_HTML_USER_TEXT.md](M5_HTML_USER_TEXT.md) — checked read-only ASCII text report.
- [M5_HTML_MULTI_REPORT.md](M5_HTML_MULTI_REPORT.md) — bounded repeated reports under a syscall budget.
- [M5_HTML_EXIT_STATUS.md](M5_HTML_EXIT_STATUS.md) — `<halt code="0..255"/>` exit status.
- [M5_HTML_U64_OUTPUT.md](M5_HTML_U64_OUTPUT.md) — full unsigned 64-bit output.
- [M5_HTML_I64_OUTPUT.md](M5_HTML_I64_OUTPUT.md) — signed user numeric reports.

### Faults, timeouts and per-task context

- [M5_USER_TIMEOUT.md](M5_USER_TIMEOUT.md) — x2APIC timeout of a non-yielding user program.
- [M5_USER_FAULT_RECOVERY.md](M5_USER_FAULT_RECOVERY.md) — guarded CPL3 fault recovery to the live UART shell.
- [M5_USER_SYSCALL_FRAME.md](M5_USER_SYSCALL_FRAME.md) — malformed Ring3 syscall return frames retire only the task.
- [M5_USER_SYSCALL_EOF.md](M5_USER_SYSCALL_EOF.md) — `INT 0x80` at the final HKEX instruction.
- [M5_USER_BAD_IRQ.md](M5_USER_BAD_IRQ.md) — timer IRQ with a poisoned user stack.
- [M5_USER_BAD_UD.md](M5_USER_BAD_UD.md) — #UD with a poisoned user stack.
- [M5_USER_BAD_DE.md](M5_USER_BAD_DE.md) — divide error with a poisoned user stack.
- [M5_USER_BAD_GP.md](M5_USER_BAD_GP.md) — #GP with a poisoned user stack.
- [M5_USER_BAD_PF.md](M5_USER_BAD_PF.md) — page fault on IST2 after poisoning the user RSP.
- [M5_USER_BAD_TRAP.md](M5_USER_BAD_TRAP.md) — #DB/#BP trap-class frames with a corrupted user RSP.
- [M5_USER_BAD_MF.md](M5_USER_BAD_MF.md) — x87 error (#MF) retired as an owned task.
- [M5_USER_IDT_GP.md](M5_USER_IDT_GP.md) — CPL3 `int n` gate fault with the IDT error word.
- [M5_USER_POISONED_SP.md](M5_USER_POISONED_SP.md) — poisoned stack pointer's own #PF retires only its task.
- [M5_USER_OFFIMAGE.md](M5_USER_OFFIMAGE.md) — control transfers outside the verified image.
- [M5_USER_GUARD_PAGE.md](M5_USER_GUARD_PAGE.md) — non-present guard-page faults with bad RSP.
- [M5_USER_NX_STACK.md](M5_USER_NX_STACK.md) — non-executable private user stack.
- [M5_USER_ENTRY_CONTEXT.md](M5_USER_ENTRY_CONTEXT.md) — deterministic fresh CPL3 integer register state.
- [M5_USER_X87_CONTEXT.md](M5_USER_X87_CONTEXT.md) — fresh legacy x87 context and cleanup.
- [M5_USER_SSE_CONTEXT.md](M5_USER_SSE_CONTEXT.md) — legacy SSE context and fault containment.
- [M5_USER_SEGMENT_CONTEXT.md](M5_USER_SEGMENT_CONTEXT.md) — fresh FS/GS segment context.

## Browser demo, Boot Lab and website

- [M5_WEB_LIVE.md](M5_WEB_LIVE.md) — dedicated GitHub Pages live page booting HTML-compiled Ring3 code.
- [M5_WEB_LOCAL_ISO.md](M5_WEB_LOCAL_ISO.md) — boot your own locally built HTMLK ISO in GitHub Pages.
- [M5_WEB_BOOT_JOURNAL.md](M5_WEB_BOOT_JOURNAL.md) — actual BIOS/VGA and COM1 boot journal with bounded replay.
- [BOOT_LAB_LIVE_TRACE.md](BOOT_LAB_LIVE_TRACE.md) — Boot Lab live BIOS/COM1 observation and ISO-matched HTML source.
- [WEBSITE_DESIGN.md](WEBSITE_DESIGN.md) — site design system and page intent.
- [website-review/README.md](website-review/README.md) — saved before/after site review screenshots.

## Direct x86-64 backend (N2–N4)

- [NATIVE_BACKEND.md](NATIVE_BACKEND.md) — N1 research, N0 typed IR and the N2/N3/N4 overview.
- [N2_NATIVE_BACKEND.md](N2_NATIVE_BACKEND.md) — Linux direct machine-code backend (§1–§8), optimization ledger N2.4–N2.83 (§9–§90), the #502 ENTER-prologue revert (§73), N2.70's hot-path trims with the #500 for-index alias fix (§74), N2.71's register-resident `<read mode="word">` table scanner (§75), N2.72's one-index memory-operand read-modify-write for static `.bss` word arrays (§76), correctness fixes #518 that exclude the destination's own slot from slot-homed in-place updates (§77) and #521 that keep a nested array-load index's own bounds check (§78), N2.73's redundant shift-count mask elision on bounded `u64` shifts (§79), N2.74's branchless bit-tested counter/accumulator increments (§80), correctness fix #532 that keeps a select condition's reads live in dead-store elimination (§81), N2.75's absolute-addressed static `.bss` word indexing plus one-uop shift-base literal (§82), N2.76's loop-counter register sharing for disjoint nested `<let>`s (§83), N2.77's range-decided unsigned branch pruning (§84), N2.78's destination-form nested leaf chains and indexed frame word read-modify-write (§85), N2.79's loop-versioned array bounds guards for bounded leaf loops (§86), N2.80's `read_word` fast-path scanner for Linux word reads (§87), N2.81's non-zero `<for>` index counter aliasing and in-place magic-mod-zero compare (§88), N2.82's `read_line` fast-path scanner for Linux line reads (§89), and N2.83's RCX-homed bounded-shift counter scalar for `sieve` (§90).
- [N3_NATIVE_BACKEND.md](N3_NATIVE_BACKEND.md) — the same emitter packaging a Ring3 HKEX user program.
- [N4_NATIVE_BACKEND.md](N4_NATIVE_BACKEND.md) — a relocatable kernel object linked and booted for real.

## Agent and repository governance

- [AGENT_GOVERNANCE.md](AGENT_GOVERNANCE.md) — read-before-write, canonical ownership, mutation scope and post-write verification.
- [AGENT_WORK_QUEUE.md](AGENT_WORK_QUEUE.md) — lightweight GitHub-native coordination against duplicate/conflicting work.
- [AGENT_COMMIT_IDENTITY.md](AGENT_COMMIT_IDENTITY.md) — public-safe author and Agent co-author identity rules.
- [AGENT_MEMORY.md](AGENT_MEMORY.md) — durable, public-safe cross-session lessons only.
- [agent-evals/README.md](../agent-evals/README.md) — advisory feature-to-regression map and evaluation harness notes.
- [Roadmap task issue template](../.github/ISSUE_TEMPLATE/roadmap-task.md) · [Pull request template](../.github/pull_request_template.md) · [Security policy](../.github/SECURITY.md).

## Templates, archive and maintenance

- [DOCUMENTATION_GUIDE.md](DOCUMENTATION_GUIDE.md) — document types, owners, volatility budgets, evidence wording, contract checks and archive steps.
- [templates/DOCUMENTATION_PLAN.md](templates/DOCUMENTATION_PLAN.md) — plan a non-trivial documentation change before writing prose.
- [templates/STATUS_CHANGE.md](templates/STATUS_CHANGE.md) — one-row status entry and full capability record.
- [templates/DELIVERY_RECORD.md](templates/DELIVERY_RECORD.md) — short shipped-change record for STATUS/ROADMAP sync.
- [templates/CHANGE_PLAN.md](templates/CHANGE_PLAN.md) — plan a substantial code/system change with evidence classes.
- [archive/README.md](archive/README.md) — archive rules and snapshot register.
- [archive/STATUS_HISTORY.md](archive/STATUS_HISTORY.md) · [archive/ROADMAP_HISTORY.md](archive/ROADMAP_HISTORY.md) · [archive/README_HISTORY.md](archive/README_HISTORY.md) — full pre-2026-12-25 snapshots.

## Maintenance rule

Update the **one authoritative owner**, then fix contradictory references.
Historical snapshots stay in [archive/](archive/README.md) and are never edited
into current truth.

Run these after documentation or roadmap edits:

```sh
python3 scripts/check_docs.py
python3 scripts/roadmap.py --check
python3 scripts/agent_feature_map.py validate
```

`check_docs.py` validates local links, images and section anchors in every
Markdown document (excluding `.agents/`, `build/` and `node_modules/`) and
fails when [README.md](../README.md) or [STATUS.md](STATUS.md) states a public
Boot Lab demo count that disagrees with the `#kernel-demo` options in
`site/play.html`.
Agents can request a read-only roadmap plan with `python3 scripts/roadmap.py
--json`. See [DOCUMENTATION_GUIDE.md](DOCUMENTATION_GUIDE.md) for the full
procedure.
