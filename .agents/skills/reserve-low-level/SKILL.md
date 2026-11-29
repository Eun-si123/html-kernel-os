---
name: reserve-low-level
description: Compiler, kernel, native runtime, cross-compilation and memory-safety work.
---

# reserve-low-level

Identify target architecture, ABI, privilege level, toolchain and execution environment. For languages distinguish parser, typed representation, lowering, linking and actual execution; use independent reference behavior and invalid-input cases. For native code audit bounds, lifetimes, alignment, overflow, concurrency and ownership. Select compatible sanitizers or static checks for the suspected defect; absence of a report is not proof. Verify generated artifact and target behavior separately from host compilation. Use isolated emulation before real hardware where appropriate; preserve known-good boot and recovery paths. Do not execute untrusted binaries on the host.
