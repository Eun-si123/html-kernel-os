# M5-E3-V — a poisoned Ring3 stack pointer's own #PF retires only its task

**Scope:** trusted, explicitly loaded bounded HKEX program in the opt-in native Ring3 fault-recovery shell. Local BIOS QEMU acceptance PASS; exact PR-head GitHub CI and the final merge are separate gates. M6 physical hardware NOT RUN. Not an untrusted-program security sandbox.

## Reproduced before patched (main `0bf95b5`, real BIOS QEMU q35, `-cpu qemu64,+x2apic`)

M5-E3-H/J already own a CPL3 #PF whose **CR2 is the single guard page above the stack top**, and M5-E3-I/E/F/Q own #DE/#UD/#MF/#DB/#BP with a poisoned saved user RSP. The remaining half of the same family was still fatal: when the **poisoned RSP itself forms the faulting address**, a real stack instruction faults outside that one page and no gate admits it, so `panic()` ends the **entire UART shell**:

| program (valid bounded HKEX) | CPU | error | CR2 | guest |
|---|---|---|---|---|
| `xorq %rsp,%rsp; push %rax` | #PF V=0E | `6` | `0xFFFFFFFFFFFFFFF8` | exit **45** |
| `xorq %rsp,%rsp; call 1f` | #PF V=0E | `6` | `0xFFFFFFFFFFFFFFF8` | exit **45** |
| `xorq %rsp,%rsp; pop %rax` | #PF V=0E | `4` | `0x0` | exit **45** |
| `xorq %rsp,%rsp; ret` | #PF V=0E | `4` | `0x0` | exit **45** |
| `xorq %rsp,%rsp; mov 0x1000(%rsp),%rax` | #PF V=0E | `4` | `0x1000` | exit **45** |
| `movabsq $0x400000000000,%rsp; push %rax` | #PF V=0E | `6` | `0x3FFFF8` (BASE−8) | exit **45** |
| `xorq %rsp,%rsp; pushfq` | #PF V=0E | `6` | `0xFFFFFFFFFFFFFFF8` | exit **45** |

Every one of them printed the real `M3_IST_PF_STACK_OK` diagnostic first, so the CPU genuinely delivered the fault on **TSS.IST2** from CPL3; the frame was correct and only the address bound rejected it.

Already safe on the same image, measured in the same session (no change in this PR):

| program | outcome |
|---|---|
| `movabsq $0x8000000000000000,%rsp; push %rax` (non-canonical) | `M5_E3_USER_GP_BAD_RSP_RETIRED` under QEMU TCG, which misreports a non-canonical stack reference as `#GP(0)` (QEMU TCG bug #928/#4205); real hardware/KVM raise **`#SS(0)`** (vector 12), now contained the same way — see below |
| `xorq %rsp,%rsp; int $0x80` | `M5_E_USER_BAD_SYSCALL_FRAME` (the syscall proof never trusts user RSP) |
| `movabsq $0x400000002800,%rsp; push %rax` (guard page) | `M5_E3_USER_PF6_GUARD_BAD_RSP_RETIRED` (M5-E3-J) |

## Why the existing gates rejected it

`htmlk_m5_bad_pf_stack_owned()` (M5-E3-H/J) is deliberately narrow: error 5 needs a supervisor-high CR2, error 7 needs the RX code page, and errors 4/6 need CR2 **inside** `[USER_STACK, USER_STACK+4096)`. That bound describes a task whose RSP is still valid and merely walks past the stack top. Once the RSP is already outside the task's two mapped private pages, the address a real `push`/`call`/`pop`/`ret` or a stack-relative load forms is *whatever that pointer plus its displacement is*: `0`, `0xFFFFFFFFFFFFFFF8`, `BASE-8`, or a far displacement. `docs/M5_USER_BAD_PF.md` recorded that gap as a scope limit ("all other #PF error codes, including 4, remain unhandled in the second-chance bad-RSP path"), and `scripts/test_m5_user_bad_pf_stack.py` fixed the fatal exit 45 as a negative control.

## Change (additive, `boot/` only)

- `boot/user_fault_policy.c` adds `htmlk_m5_bad_pf_poisoned_sp_owned()`:
  - the same `pf_frame_owned()` proof every other #PF gate uses — exact CPU error word at trusted **IST2 top − 48**, five-word IRET frame at **IST2 top − 40**, CPL3 `CS=0x2b`/`SS=0x33`, RFLAGS/IF, live selected app, six owned frames, active private CR3 distinct from the saved kernel CR3, trusted supervisor return stack, high-canonical aligned IST2 top;
  - the **unchanged** poisoned-RSP precondition and in-image executable RIP from `bad_rsp_owner_valid()` (`RSP <= BASE+4096 || RSP > STACK`);
  - exactly the two **not-present** CPL3 data forms, error `4` (read) and `6` (write);
  - CR2 outside both mapped private pages (the RX code page and the RW stack page). It is otherwise diagnostic and never dereferenced, exactly as in the strict M5-E1 gate, which has never bounded CR2.
  - present forms 5 and 7 stay with `htmlk_m5_bad_pf_stack_owned()`; that gate and its markers are not widened.
- `boot/user_probe.c` reports the new class with its own markers `M5_E3_USER_PF4_POISONED_SP_RETIRED` / `M5_E3_USER_PF6_POISONED_SP_RETIRED` after the existing gate rejects.
- `boot/exception_idt.c` is **unchanged**: vector 14 already calls the bad-user-RSP #PF wrapper, and the new gate is reached from there. No new IDT vector, gate or dispatch branch.

The ownership argument does not need the address bound: a supervisor-origin or kernel #PF can never present a CPL3 CS/SS, the exact IST2-top−40 frame, the task's own private CR3, six live frames and the trusted saved kernel return. U/S=1 in the error word is the CPU's own statement that CPL3 caused the access. So the only thing this gate adds is "the task's own stack pointer was already outside its mappings, so the address it formed is its own". No mapping, fixup or instruction retry is performed, and the saved user RSP is never dereferenced.

## Evidence

**Host GCC UBSan `-O0` and `-O3`** (`tests/native/test_user_fault_policy.c`, run by `python -m unittest tests.test_user_fault_policy`): poisoned CR2 forms `0`, `0xFFFFFFFFFFFFFFF8`, `0x1000`, `BASE-8`, the guard page, `STACK+4096` and a supervisor address are admitted for errors 4 and 6; all 128 low error words prove only 4/6 pass; CR2 inside either mapped private page, a valid user RSP, forged frame/error-word position, displaced IST2 top, CPL0 CS/SS, wrong or saved CR3, five live frames, no active app, an already retired task, an out-of-image RIP, IOPL/TF/NT flags, error 5/7 and a NULL context are all rejected; the older gate's guard-page/supervisor/code-page contract still passes unchanged.

**Real BIOS QEMU** (`scripts/test_m5_user_bad_pf_stack.py`, an already-registered CI step):

- no-timer (E1) boot: the previously fatal `bad-pf4-null` program now reports `M5_E3_USER_PF4_POISONED_SP_RETIRED`, reclaims six frames and is followed by a healthy HTML program; #PF5 and #PF7 keep their own markers;
- new x2APIC image, **two complete boots**: five independently assembled poisoned-pointer programs (`push`/`call`/`pop`/`far stack load`/`code-page-base push`) each retire only their task (`PF6×3`, `PF4×2`), every one is followed by a healthy HTML user program, one real nonyielding timeout, one ordinary `/apps/fault-pf.hke` fault and a clean `exit` — 6 faults, 7 healthy reruns, no `M3_EXCEPTION`;
- legacy standalone M5-C1 builds of both the M5-E3-H program and the new `push` program still exit **45** with `M3_EXCEPTION V=0E`, so the retirement stays opt-in;
- the pre-existing M5-E3-H/J x2APIC three-boot section (4 #PF5 + 1 #PF7, 6 HTML reruns, 1 timeout) still PASSes unchanged.

**Mixed lifecycle** (`scripts/test_m5_process_lifecycle_stress.py`, registered CI step): three complete boots now interleave **10** genuine CPU faults — including the new poisoned-SP #PF — with 2 real x2APIC timeouts, 2 invalid-syscall retirements, 10 healthy programs and a clean HTML exit.

## Limits

Still only trusted, compile-time ROMFS HKEX images in the opt-in shell. This closes the not-present stack-pointer #PF forms; it does not add a general #PF fixup, nested-exception safety, #AC/#NM, FS/GS/FPU/SMP context, an ELF loader or a universal untrusted-binary sandbox. `#AC` (17) stays untestable here because QEMU TCG does not implement it, and `#NM` needs `CR0.TS/EM` for the app lifetime, which would break every legitimate FPU task. No UEFI, XSAVE/AVX or physical hardware claim. [M5 tracking issue #75](https://github.com/Eun-si123/html-kernel-os/issues/75).

*2026-12-25 follow-up:* the M5-E3-H/J gate now also owns the error-7 write form on a present supervisor page (canonical-high CR2, the symmetric sibling of error 5), and the strict M5-E1 #PF validator admits only error words 4–7; see the [M5-E3-H follow-up](M5_USER_BAD_PF.md#2026-12-25-follow-up--supervisor-page-write-pf7-and-strict-pf-error-mask).

*2027-01-01 follow-up (N-1): CPL3 `#SS(0)` (vector 12).* Intel SDM Vol. 1 §3.3.7.1 makes a non-canonical explicit/implied **stack** reference (`PUSH`/`POP`, or `RSP`/`RBP` as base) raise `#SS`, not `#GP`; on real x86-64 hardware and KVM `movabsq $0x8000000000000000,%rsp; push %rax` therefore delivers vector 12 with error word 0, while QEMU TCG (issues #928/#4205) wrongly raises `#GP(0)` and masked the gap. `#SS` is an error-code exception with the same `TSS.RSP0-48` error word / `TSS.RSP0-40` five-word IRET frame as `#GP`. `boot/exception_idt.c` `vector_12` now routes a CPL3 frame to the dual runtime (`htmlk_m5_dual_fault(12,…)`, dual policy admits error word 0 only) and to the single recovery shell's strict, poisoned-RSP and off-image gates (`htmlk_m5_ss_user_error()`, `htmlk_m5_bad_ss_stack_owned()`, `htmlk_m5_offimage_ss_owned()`), reusing the exact `#GP` frame geometry and owner proofs. **Error word 0 only:** any nonzero `#SS` word (including the selector and IDT words `#GP` admits) and any CPL0 origin still fail-stop `panic(12,…)`. Markers `M5_E_USER_SS_0`, `M5_E3_USER_SS_BAD_RSP_RETIRED`, `M5_E3_USER_OFFIMAGE_SS_RETIRED`. QEMU TCG cannot empirically raise `#SS` here, so host UBSan policy tests cover the vector-12 error-word matrix (0 admitted, nonzero rejected, CPL0/forged frames rejected) and existing QEMU tests are regression-only; KVM/physical-hardware `#SS(0)` reproduction is NOT RUN.
