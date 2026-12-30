# M5-E3-U — CPL3 `int n` gate fault (#GP with the IDT error word) retires only the task

**Scope:** trusted, explicitly loaded bounded HKEX program in the opt-in native Ring3 fault-recovery shell. Local BIOS QEMU acceptance PASS; exact PR-head GitHub CI and the final merge are separate gates. M6 physical hardware NOT RUN. Not a general untrusted-program security sandbox.

## Reproduced before patch (main `57f3c32`, real BIOS QEMU q35)

A Ring3 program needs **one two-byte instruction** to destroy the whole UART shell. Executing `int $n` for any vector whose IDT gate the kernel does not publish for user calls raises a real CPU general-protection fault (vector 13) and the kernel fail-stopped:

| program | CPU error word | debugcon | guest |
|---|---|---|---|
| `int $0x00` (gate present, DPL0 — the #DE gate) | `0x0000000000000002` | `M3_EXCEPTION V=0D`, `M3_RIP=0x000040000000000B` | exit **45** |
| `int $0x40` (unpublished in the no-timer build) | `0x0000000000000202` | `M3_EXCEPTION V=0D` | exit **45** |
| `int $0x81` (unpublished) | `0x000000000000040A` | `M3_EXCEPTION V=0D` | exit **45** |
| `int $0xff` (unpublished) | `0x00000000000007FA` | `M3_EXCEPTION V=0D` | exit **45** |
| `xorq %rsp,%rsp; int $0xff` | `0x00000000000007FA` | `M3_EXCEPTION V=0D`, `M3_RIP=0x000040000000000E` | exit **45** |

`0x002 / 0x202 / 0x40A / 0x7FA` are the architected `int n` error words `vector*8 + 2`: bits 0..2 are EXT=0, IDT=1, TI=0 and bits 3..15 hold the IDT vector. The saved RIP is the `int` instruction itself, inside the verified image, so this is a fault-class #GP exactly like the already-guarded privileged-instruction form — only the error word differs. `int $3` (DPL3 gate → #BP) and `int $0x80` (DPL3 gate → syscall) behave as before.

## Why the existing gates rejected it

M5-E3-P added `htmlk_m5_gp_selector_error()` for the legacy segment-selector word and stated that "IDT-bit forms remain fail-stop", on the assumption that only kernel or hardware origin code can produce them. That assumption is wrong for CPL3: `int n` is a normal user instruction, and the CPU reports a gate it cannot use as the IDT index form. So both the strict frame policy and the poisoned-RSP #GP wrapper rejected every `int n` gate fault and `panic()` killed the live shell.

## Change (additive, `boot/` only)

- `boot/user_fault_policy.c` adds two pure predicates and uses them in exactly three places:
  - `htmlk_m5_gp_idt_error(uint64_t)`: the error word must be 16-bit, `(error & 7) == 2` (EXT=0, IDT=1, TI=0) and `error <= 255*8 + 2`, i.e. an index inside the 256 architected IDT vectors.
  - `htmlk_m5_gp_user_error(uint64_t)`: the union `error == 0 || selector form || IDT form`. It is deliberately a union instead of widening either single-form predicate, so a caller (and the test matrix) can still ask for exactly one form.
  - used by `htmlk_m5_user_fault_frame_valid()` (vector 13 only), `htmlk_m5_bad_gp_stack_owned()` (strict bad-user-RSP #GP) and `htmlk_m5_offimage_gp_owned()` (M5-E3-S out-of-image #GP).
- `boot/user_probe.c` reports the new class with its own markers: `M5_E_USER_GP_IDT` (intact stack) and `M5_E3_USER_GP_IDT_BAD_RSP_RETIRED` (poisoned stack). `M5_E_USER_GP_0` / `M5_E_USER_GP_SEL` / `M5_E3_USER_GP_BAD_RSP_RETIRED` / `M5_E3_USER_GP_SEL_BAD_RSP_RETIRED` are unchanged for their own forms.
- `boot/exception_idt.c` is **unchanged**: vector 13 already passes the hardware error word to these gates, so no new IDT entry, vector or dispatch branch was added.

Every other proof is untouched: exact error word at trusted TSS.RSP0−48 with the five-word IRET frame at −40, CPL3 CS/SS, RFLAGS/IF, live selected app, six owned frames, active private CR3 distinct from the saved kernel CR3, trusted supervisor return stack, and the in-image/out-of-image RIP bounds. CPL0-origin frames, forged frames, wrong CR3, the EXT external-event bit, the TI bit, 32-bit error words, an index above 255, and every non-#GP vector still fail closed. Legacy M5-C1 (`HTMLK_M5_USER_FAULT_RECOVER` off) still fail-stops on the same program.

## Evidence

**Host GCC UBSan `-O0` and `-O3`** (`tests/native/test_user_fault_policy.c`, run by `python -m unittest tests.test_user_fault_policy`):

- all 256 architected IDT words `vector*8 + 2` are admitted by `htmlk_m5_gp_idt_error()`, `htmlk_m5_gp_user_error()` and the real `htmlk_m5_bad_gp_stack_owned()` gate, and rejected for vectors 0, 6 and 14 by the strict policy while vector 13 accepts them;
- an exhaustive loop over **all 65536 16-bit error words** classifies each one, proves the union predicate equals `0 || selector || IDT`, and proves the real #GP gate rejects every word outside the union;
- `0x3` (EXT), `0x7fb` (IDT + EXT), `0x7fe` (TI pattern), `0x802`/`0x1fffa` (index > 255), `0x10002`, `0x8000000000000002` and `UINT64_MAX-5` stay fatal;
- `htmlk_m5_gp_selector_error()` is unchanged by M5-E3-U (the previous selector matrix still passes), and every earlier forged-frame/misaligned-error-word/CPL0 negative still passes. (A later F-1 fix on 2026-12-31 widened the selector form to admit every 16-bit EXT=0/IDT=0 word, including LDT index 0, TI=1 selector `0x4`–`0x7` and its architected word `0x0004`; see [M5_USER_FAULT_RECOVERY.md](M5_USER_FAULT_RECOVERY.md).)

**Real BIOS QEMU** (`scripts/test_m5_user_bad_gp_stack.py`, an already-registered CI step):

- new E1 no-timer boot: `int $0` / `int $0x40` / `int $0xff` with an intact stack each report `M5_E_USER_GP_IDT`, and `xorq %rsp,%rsp; int $0xff` reports `M5_E3_USER_GP_IDT_BAD_RSP_RETIRED`; after each of the four the shell reclaims six frames and runs a separately compiled healthy HTML program (4 faults, 4 reclaims, 4 healthy reruns, clean `exit`), `M3_EXCEPTION` never appears;
- legacy standalone M5-C1 image with the same `int $0xff` program still exits **45** with `M3_ERROR=0x00000000000007FA`, so the retirement stays opt-in;
- the pre-existing M5-E3-G/P sections (4 poisoned-stack privileged-I/O #GP, 1 poisoned-stack selector #GP, 3× x2APIC boots, selector legacy fail-stop) still PASS unchanged.

## Limits

Still only trusted, compile-time ROMFS HKEX images in the opt-in shell — no untrusted-binary sandbox claim. `int n` for a *published* DPL3 gate (3, 0x80) never faults, so this gate only ever sees gate descriptors the user may not use. #AC (vector 17) and #NM (vector 7) remain unguarded and untestable here: QEMU TCG does not implement `#AC` at all (measured with CR0.AM=1, RFLAGS.AC=1 and a misaligned CPL3 load — no exception), and `#NM` needs the kernel to set CR0.TS/EM for the app lifetime, which would break every legitimate FPU task. No SMP, UEFI, XSAVE/AVX, or physical hardware claim. [M5 tracking issue #75](https://github.com/Eun-si123/html-kernel-os/issues/75).
