# HTML Kernel OS — documentation hub

Start with [AGENTS.md](../AGENTS.md) for AI collaborators and [README.md](../README.md) for humans. This small repository borrows **the structure**, not unrelated product-specific rules, from TeamForge and BetterNet-App.

| Question | Canonical document |
| --- | --- |
| What is actually implemented and tested? | [STATUS.md](STATUS.md) |
| **What to build next, with clear pass/fail gates?** | [ROADMAP.md](ROADMAP.md) |
| How can an HTML-based language be easy like Python? | [LANGUAGE_DESIGN.md](LANGUAGE_DESIGN.md) |
| How can people and coding agents check, build and run native HTMLK programs, with verified ABI? | [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md) |
| How do IDEs obtain genuine compiler diagnostics and completion via LSP? | [M2_LANGUAGE_LSP.md](M2_LANGUAGE_LSP.md) |
| Where can people and agents inspect the public canonical supported tags/attributes? | [M2_PUBLIC_LANGUAGE_GRAMMAR.md](M2_PUBLIC_LANGUAGE_GRAMMAR.md) |
| Can the *real* Python HTMLK compiler generate x86 C inside the browser? | [M2_BROWSER_COMPILER_C.md](M2_BROWSER_COMPILER_C.md) |
| Can a second native TinyCC backend produce source-proven RX-only HKEX and run it in QEMU? | [M2_TCC_NATIVE_PROOF.md](M2_TCC_NATIVE_PROOF.md) |
| Can the browser itself emit a real x86-64 HKEX image from the visitor's source? | [M2_BROWSER_HKEX.md](M2_BROWSER_HKEX.md) |
| How to write an app using `<program><main>` instead of `<kernel><onboot>`? | [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md) |
| How can I write HTML in the browser, download, compile, and boot a real ISO? | [M2_WEB_EDITOR.md](M2_WEB_EDITOR.md) |
| How can I view the real BIOS-first boot timeline and replay captured VGA/UART? | [M5_WEB_BOOT_JOURNAL.md](M5_WEB_BOOT_JOURNAL.md) |
| Which M2 language features are actually implemented and what are the limits? | [M2_LANGUAGE_CONTRACT.md](M2_LANGUAGE_CONTRACT.md) |
| Where are runnable algorithm examples and independent output checks? | [Algorithm examples](../examples/algorithms/README.md) |
| Which source forms compile, and which inputs are rejected with what diagnostic? | [M2_SYNTAX_BOUNDARY.md](M2_SYNTAX_BOUNDARY.md) |
| How do I write a flat multi-way branch without nested `<else><if>`? | [M2_BRANCH_CHAINS.md](M2_BRANCH_CHAINS.md) |
| Which language features work on Linux, kernel, Ring3 and the browser, and what is refused by name? | [TARGET_PARITY.md](TARGET_PARITY.md) |
| How can we reach C++/Rust-class native speed? | [PERFORMANCE.md](PERFORMANCE.md) |
| Can HTMLK compile directly to native code without C, and which backend? | [NATIVE_BACKEND.md](NATIVE_BACKEND.md) |
| Does the direct x86-64 backend actually emit and execute real machine code, and what is still missing? | [N2_NATIVE_BACKEND.md](N2_NATIVE_BACKEND.md) |
| Can that same backend package a Ring3 HKEX user program that real CPL3 executes? | [N3_NATIVE_BACKEND.md](N3_NATIVE_BACKEND.md) |
| Can that same backend emit a kernel object that a real BIOS QEMU boot executes at ring 0? | [N4_NATIVE_BACKEND.md](N4_NATIVE_BACKEND.md) |
| Which assumptions, hazards and unknowns matter? | [PROJECT_RISKS.md](PROJECT_RISKS.md) |
| Which test/evidence class is required? | [VALIDATION.md](VALIDATION.md) |
| How do two distinct Ring3 CR3s survive a task CPU fault? | [M4_FAULT_ISOLATION.md](M4_FAULT_ISOLATION.md) |
| How are bounded variable-size kernel heap blocks served from owned 4KiB frames? | [M3_KERNEL_HEAP.md](M3_KERNEL_HEAP.md) |
| How do owned frames become kernel virtual addresses, and how is a mapping torn down before the frame is reused? | [M3_KERNEL_HEAP_VM.md](M3_KERNEL_HEAP_VM.md) |
| How does the opt-in M5-A real embedded read-only filesystem work? | [M5_ROMFS.md](M5_ROMFS.md) |
| How does real QEMU UART command input read embedded files? | [M5_SERIAL_CONSOLE.md](M5_SERIAL_CONSOLE.md) |
| How do HTML apps print repeatedly while keeping a kernel-enforced syscall budget? | [M5_HTML_MULTI_REPORT.md](M5_HTML_MULTI_REPORT.md) |
| How does a Ring3 HTML app safely pass printable text to the UART shell? | [M5_HTML_USER_TEXT.md](M5_HTML_USER_TEXT.md) |
| Can the same HTML-like language compile into a separate Ring3 user executable? | [M5_HTML_USER_PROGRAM.md](M5_HTML_USER_PROGRAM.md) |
| How does M5-C1 ROMFS user code run in real CPL3? | [M5_USER_LOADER.md](M5_USER_LOADER.md) |
| How can a real UART command launch a separate Ring3 program and return to shell? | [M5_INTERACTIVE_RUN.md](M5_INTERACTIVE_RUN.md) |
| How do actual CPL3 #GP/#PF/#UD exceptions terminate just the task and recover the prompt? | [M5_USER_FAULT_RECOVERY.md](M5_USER_FAULT_RECOVERY.md) |
| How does compilation work, and what does not work? | [ARCHITECTURE.md](ARCHITECTURE.md) |
| What has been decided versus proposed? | [DECISIONS.md](DECISIONS.md) |
| What did the founder answer in interviews 1–20, including deferred choices? | [INTERVIEW_DECISIONS.md](INTERVIEW_DECISIONS.md) |
| What to implement next across kernel/Linux/browser tracks? | [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) |
| What should agents do before GitHub changes? | [AGENT_GOVERNANCE.md](AGENT_GOVERNANCE.md) |
| How to avoid duplicate / conflicting agent work? | [AGENT_WORK_QUEUE.md](AGENT_WORK_QUEUE.md) |
| How are AI commits credited safely? | [AGENT_COMMIT_IDENTITY.md](AGENT_COMMIT_IDENTITY.md) |
| Where are durable lessons kept? | [AGENT_MEMORY.md](AGENT_MEMORY.md) |
| Which files own which implementation? | [../CODEMAP.md](../CODEMAP.md) |
| How are regressions routed across agents? | [../agent-evals/README.md](../agent-evals/README.md) |
| Which external research informed the next improvements, and is the published site really the committed build? | [RESEARCH_IMPROVEMENTS_20261213.md](RESEARCH_IMPROVEMENTS_20261213.md) |
| What do agent-first languages do for diagnostics, what did HTMLK change because of it, and what did a five-language model pilot measure? | [AGENT_LANGUAGE_COMPARISON.md](AGENT_LANGUAGE_COMPARISON.md) |

## One authoritative owner per fact

- Live code and tests define behavior; exact-head CI defines what automation really executed.
- [STATUS.md](STATUS.md) tracks verified capabilities, not planned milestones.
- [ARCHITECTURE.md](ARCHITECTURE.md) explains technical design and limitations.
- [DECISIONS.md](DECISIONS.md) records user decisions and proposals without inventing approval.
- [VALIDATION.md](VALIDATION.md) defines what proof is required for source, compile, QEMU and physical-machine claims.
- [AGENT_MEMORY.md](AGENT_MEMORY.md) stores only reusable cross-session lessons not already owned elsewhere.
- GitHub Issues and PRs own the live work backlog and review discussion.

When a feature changes, update the **one authoritative** owner, then fix any contradictory status references. Historical snapshots must stay historical. Run `python3 scripts/check_docs.py` and `python3 scripts/roadmap.py --check` after roadmap/documentation edits. `check_docs.py` validates local links and also fails when [README.md](../README.md) or [STATUS.md](STATUS.md) states a public Boot Lab demo count that disagrees with the `#kernel-demo` options in `site/play.html`. Agents can request a read-only plan via `python3 scripts/roadmap.py --json`.

- [M5-E2 real Ring3 x2APIC timeout and UART shell survival](M5_USER_TIMEOUT.md).

- [M5-E3 mixed real QEMU user-process lifecycle and reclamation stress test](M5_PROCESS_LIFECYCLE_STRESS.md).

- [M5-E3-C guarded malformed Ring3 syscall frame process-only abort](M5_USER_SYSCALL_FRAME.md).

- [M5-E3 guarded last-instruction Ring3 INT80 EOF and safe terminal exit](M5_USER_SYSCALL_EOF.md).
- [M5-E3-D independently owned Ring3 x2APIC malformed user stack IRQ recovery](M5_USER_BAD_IRQ.md).

- [M5-F4 HTML Ring3 user program exit status and live UART result](M5_HTML_EXIT_STATUS.md).

- [M5-F5 full unsigned u64 from HTML user code to native COM1](M5_HTML_U64_OUTPUT.md).

- [M5-E3-E actual CPL3 UD2 after corrupted RSP and exact trusted CPU-frame recovery](M5_USER_BAD_UD.md).

- [M5-E3-F actual CPL3 divide by zero with bad RSP, shared exact CPU ownership proof](M5_USER_BAD_DE.md).

- [M5 Web Live: dedicated GitHub Pages x86-64 CPU boot of HTML-compiled Ring3 app](M5_WEB_LIVE.md).

- [M5-E3-G genuine CPU #GP after poisoned user stack and distinct 48-byte error-word proof](M5_USER_BAD_GP.md).

- [M5-E3-H real poisoned Ring3 RSP #PF5/#PF7 IST2 provenance and owner recovery](M5_USER_BAD_PF.md).

- [M5-E3-V real poisoned stack pointer #PF4/#PF6 IST2 ownership beyond the guard page](M5_USER_POISONED_SP.md).

- [M5-E3-I actual Ring3 #DB/#BP trap-class CPU frame after corrupted user RSP](M5_USER_BAD_TRAP.md).

- [M5 Web-Live C locally edited HTML compiled to custom native ISO, imported to browser](M5_WEB_LOCAL_ISO.md).
