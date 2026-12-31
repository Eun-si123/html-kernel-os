# Decision register — HTML Kernel OS

Only user-confirmed decisions belong under **Confirmed**. Proposals are not blanket permission to deploy, change GitHub settings, or claim functionality.

## Confirmed

- **Primary experiment:** write kernel/OS behavior using HTML-like syntax that can ultimately execute natively; a browser-only visual OS is insufficient.
- **Public repository:** the experiment is published in a separate public repository `Eun-si123/html-kernel-os`.
- **Personal GitHub site safety:** preserve the existing `github.io` site and use separate project-scoped testing rather than overwriting the personal homepage.
- **Cross-agent consistency:** align the agent discovery and evidence conventions with TeamForge / BetterNet-App while keeping this repo's technical scope independent.
- **Implementation honesty:** a compiler prototype is not yet a complete kernel or OS; public docs must label it accordingly.
- **Performance goal (2026-11-22):** aim for compiled native execution speed comparable to C++/Rust while keeping common programming tasks beginner-friendly like Python. This is a **goal, not measured performance**; see [PERFORMANCE.md](PERFORMANCE.md).

- **Founder interview final (2026-11-22, Q1–Q20):** HTML-like language + independent OS as long-term goals; preserve HTML-like syntax where practical; prioritize OS/kernel language first; favor common compiler and shared language, with a Linux-based practical prototype and separately verified independent-kernel track in parallel. Prefer staged implementation, measured trade-offs, and existing toolchains. See [INTERVIEW_DECISIONS.md](INTERVIEW_DECISIONS.md) for the exact responses and unresolved choices. The first accepted milestone is source-derived **real QEMU boot**; then grow kernel features, adapting success criteria to observed evidence. Browser boot is now implemented and verified in Chromium on project Pages; Windows-friendly local launching and broader OS experience remain future goals. Details, deferred choices, and measurable slices: [INTERVIEW_DECISIONS.md](INTERVIEW_DECISIONS.md), [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md). These are design goals, not currently implemented functionality.

- **Language direction (2026-11-23):** the founder welcomes developing the HTML-shaped syntax into a *complete programming language*, not merely a toy markup-to-kernel demonstration. Familiarity for people who work with HTML is a desired advantage, not an established usability result. Preserve HTML-like structure where it helps, but validate readability, actual learning effort and backend safety instead of claiming automatic ease.

- **Linux target behaves like a general-purpose language (owner decision, 2026-12-31):** the owner (Eun-si123) decided that HTMLK on the **Linux** target should behave like a normal general-purpose language, removing artificial small caps such as 64 loop iterations, 16 KiB output, 16 arrays and 8 struct slots. Linux now keeps only generous compiler-resource ceilings (8 MiB source, 1,000,000 elements, 64 nesting levels, 65,536 functions/structs/arrays/`bytes` buffers, 4,096 struct slots and switch cases, non-recursive call depth 4,096, 1 MiB per `<print>`, 256 modules nested 32 deep) plus **real memory checks** (1 GiB static storage for top-level arrays, a 2 MiB static frame path, the 4 MiB recursion budget), each failing as a located compile error. This **supersedes the 2026-11-29 "keep the verified bounded core" ergonomics decision for the Linux target** ([LANGUAGE_DESIGN.md](LANGUAGE_DESIGN.md#2026-11-29-ergonomics-decision)). Kernel ring0 and Ring3/browser limits are intentionally **unchanged** in this step; whether to lift them (and whether Ring3 should rely on its mandatory timeout instead of static caps) and the exact Linux ceiling numbers remain open owner decisions. Numbers: [M2_SYNTAX_BOUNDARY.md](M2_SYNTAX_BOUNDARY.md#limits); evidence: `tests/test_linux_general_limits.py`.

## Proposals / not yet authorizations

- **M3 private x86-64 page table experiment (PR #41):** accept only one reserved canonical PML4 slot in a newly allocated private root; leave Limine's original table immutable. Use five USABLE 4KiB frames, supervisor-only PTEs and a host+QEMU invalid-mapping check. General memory managers, process memory protection, TSS/IST and boot-on-real-PC remain future decisions. No automatic enabling of this probe in default kernels.


- **M3 CPU exception semantics (experimental PR #40):** enable an opt-in x86-64 IDT for CPU exceptions with distinct real QEMU #DE/#UD/#GP/#PF negative controls; log RIP/error/CR2 and halt rather than trying to resume at a corrupted instruction. No IRQ enabling, TSS/IST, physical PC claims or automatic installation to legacy images without a separately validated acceptance gate.


- **M3 on-screen console (implemented in experimental PR #39):** request a Limine framebuffer only for an explicit video ISO; support validated 32-bit RGB, render a small original ASCII bitmap font, and keep COM1 as an independent fallback. A working QEMU monitor screenshot is necessary before claiming an on-screen result; public v86 presentation, keyboard input and language syntax design remain separate unapproved changes. The freestanding GCC CPU architecture must be pinned to x86-64 baseline (prevent unsupported BMI2 SHLX).

- **M2 array safety semantics (proposed 2026-11-23; merged and later extended — see [STATUS.md](STATUS.md) and [TARGET_PARITY.md](TARGET_PARITY.md)):** support bounded 1..64-element (and, since 2026-12-31, Linux top-level 1..134,217,728-element within a 1 GiB static budget), zero-initialized per-scope arrays without raw pointer escape; literal out-of-bounds accesses fail at compile-time, computed out-of-bounds accesses fatally trap with distinct kernel/Linux markers. This does **not** establish full memory safety, and broader memory-safety/syntax changes still need deliberate review.


- **M2 integer division semantics (2026-11-23, proposed; merged — see [STATUS.md](STATUS.md)):** use C-style integer `/` (truncate toward zero) and `%` (remainder matches dividend sign), reject literal zero, trap dynamic zero, define `INT_MIN/-1` wrap and zero remainder. Python `//` remains unsupported due to conflicting rounding expectations. Formal long-term specification stability remains open; see [M2_LANGUAGE_CONTRACT.md](M2_LANGUAGE_CONTRACT.md).


- **Long-term compiler backend** (keeping the direct x86-64 emitter vs. adopting LLVM/Cranelift for broader optimization/architectures): not finalized. Direct x86-64 backends N2 (Linux ELF), N3 (Ring 3 HKEX), and N4 (kernel object) are implemented and verified alongside the generated-C differential oracle ([NATIVE_BACKEND.md](NATIVE_BACKEND.md)); UEFI and physical hardware remain unverified.
- **Benchmark threshold and release targets:** exploratory build/launch, fixed-kernel, and 14-program measurements are recorded in [PERFORMANCE.md](PERFORMANCE.md), but a numeric C++/Rust throughput target and steady-state kernel benchmark gate are not finalized.
- Exact language grammar and Python-level usability target: syntax rules, error behavior, expressions, type/ownership/unsafe contract, safe kernel libraries, and required novice comparison. See [LANGUAGE_DESIGN.md](LANGUAGE_DESIGN.md); example proposed tags are **not implemented**.
- Timeline and resource commitment of M1–M6; the roadmap sets **dependencies and acceptance criteria**, not agreed delivery dates or guaranteed feasibility.
- GitHub Pages deployment details beyond the user-authorized project-scoped `/html-kernel-os/` website (for example private hosting, domain changes, billing, or replacement of existing personal `github.io` homepage). Project Pages activation for this public repository is user-requested.
- Operating-system scope beyond a bootable demonstrator (hardware targets, driver scope and API contracts).
- Open-source license selection, release publishing, package distribution, third-party contributions and security policy.

When a choice becomes confirmed, record the change and rationale here, update impacted authoritative documents, and avoid silently treating a proposal as implementation.
