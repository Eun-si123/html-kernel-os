# M5-E3-Q — real CPL3 x87 error (#MF) retired as an owned task

**Scope:** trusted, explicitly loaded bounded HKEX program in the opt-in native Ring3
shell (`--user-fault-recover`, with or without `--user-timeout`). Local BIOS QEMU and
host GCC UBSan PASS; exact PR-head GitHub CI/Gitleaks and final merge are separate
gates. M6 physical hardware NOT RUN. Not an untrusted-binary sandbox.

## Reproduced before patch

Two independent layers of the same defect were measured in real BIOS QEMU:

1. **The x87 error was never reported at all.** The Limine handoff reaches the kernel
   with `CR0.NE` clear — an unprivileged `SMSW` inside a loaded Ring3 task reports
   **`CR0 = 0x11`** (`PE|ET`). A task that unmasks x87 exceptions
   (`movw $0x0000,%ax; fldcw`), executes `fldz; fdiv %st(0),%st(0)` and then `fwait`
   therefore received **no exception**: the guest continued with a wrong (NaN) result
   and the task could exit normally. `docs/M5_USER_X87_CONTEXT.md` had already
   recorded that a *pending* unmasked error left by a task without a subsequent
   waiting x87 instruction does not trap; this gate shows why — there was no deferred
   `#MF` reporting path at all.
2. **Once `CR0.NE` is set, the vector was unguarded.** With NE enabled, the same
   trusted CPL3 program raised a genuine **`#MF` (vector 0x10 / 16)** and destroyed the
   whole UART kernel: real BIOS QEMU exit **45**, debugcon `M3_EXCEPTION V=10`,
   `M3_ERROR=0x0`, `M3_RIP=0x…40000000001A` at a real in-image user instruction. The
   same fatal outcome was reproduced with the saved user RSP already destroyed
   (`xorq %rsp,%rsp` after the control word was set).

`#MF` is raised by the FPU before the next x87/`WAIT` instruction; that detecting
instruction supplies the saved RIP, so the fault is fault-class (not trap-class) and
carries **no CPU error code**.

## Why this needs its own gate

`#DE` (0) and `#UD` (6) are the only two vectors the existing
`htmlk_m5_bad_noerr_fault_vector()` proof admits. `#MF` uses the same five-qword
`TSS.RSP0` frame, but it is reachable only through `CR0.NE` plus a task-controlled
control word, so it gets a distinct classifier and a distinct owner entry point
instead of widening the two-vector `#DE/#UD` contract. `#NM`, `#XM`, `#AC` and the
remaining vectors are unchanged and still fail-stop.

## Change

- `boot/user_probe.c`: while the app is loaded, and only when the loader already owns
  the x87/FX state, set `CR0.NE|MP` (deferred native `#MF` reporting). The exact
  previous `CR0` is restored on the common return path after exit, fault, syscall
  abort or timeout, and the restore is **read back**; a mismatch is a kernel
  fail-closed error (`M5_E3_USER_CR0_NOT_RESTORED`). No kernel FP arithmetic is added
  — all kernel and interrupt code stays `-mgeneral-regs-only`.
- `boot/user_fault_policy.{h,c}`: new pure `htmlk_m5_bad_fpu_fault_vector()`
  (vector 16 only) and `htmlk_m5_bad_fpu_stack_owned()`, which reuses the exact
  40-byte `TSS.RSP0` frame and bad-user-RSP owner proof but is published separately.
  `htmlk_m5_user_fault_frame_valid()` admits `#MF` only with error word 0 and a
  fault-class in-image RIP.
- `boot/exception_idt.c`: vector 16 tries the strict owned-frame policy first
  (`M5_E_USER_MF`) and the separate poisoned-stack owner proof second
  (`M5_E3_USER_MF_BAD_RSP_RETIRED`); supervisor/forged frames still `panic(16)`.
  Legacy non-opt-in builds keep the original fail-stop.

## Evidence (local, real BIOS QEMU + host UBSan)

- `scripts/test_m5_process_lifecycle_stress.py` (already in `Validate prototype`):
  each of **3** full `qemu64,+x2apic` boots now interleaves 9 genuine task exits,
  2 real x2APIC timeouts, 9 genuine CPU faults (7 previous + **1 intact-stack `#MF`
  and 1 poisoned-stack `#MF`**) and 2 invalid syscalls, ending with a clean shell
  `exit`. The intact variant reports its own `CR0` (`SMSW` → `M5_C_USER_VALUE=51`,
  i.e. `PE|MP|NE|ET`) before faulting, so the deferred error path is proven from
  inside the task; per boot there is exactly one `M5_E_USER_MF`, one
  `M5_E3_USER_MF_BAD_RSP_RETIRED`, one `M5_E_FAULT_FRAMES_RECLAIMED` per fault,
  nine reclamations and no `M5_E3_USER_CR0_NOT_RESTORED`.
- `scripts/test_m5_user_bad_de_stack.py` (already in `Validate prototype`):
  the no-timer E1 mode retires both the intact and the poisoned-stack `#MF` task with
  three six-frame reclamations and three healthy HTML reruns; three full x2APIC boots
  still prove the four `#DE` variants; and the standalone legacy M5-C1 build still
  fail-stops the same `#MF` program with QEMU exit 45 and `M3_EXCEPTION V=10`, so the
  recovery stays opt-in.
- The same script compiles a host GCC UBSan `-O0`/`-O3` matrix against
  `boot/user_fault_policy.c`: `#MF` accepts only error word 0 with a fault-class RIP,
  rejects kernel CS/SS, wrong/unaligned CR3, length 0 or oversized images, IOPL/NT/VM
  and out-of-range RSP; the classifier is exactly `{16}` and
  `htmlk_m5_bad_noerr_fault_vector(16)` stays false; the owner proof rejects valid
  user RSP, wrong frame address (`-48`, `-32`), CPL0 selectors, code-end RIP, missing
  IF, mismatched owned/saved CR3, zero saved main RSP, five live frames, an inactive
  or already terminated task and a null context.
- Regressions kept: `scripts/test_m5_user_x87_context.py` (E3-L), 
  `scripts/test_m5_user_sse_context.py` (E3-O) and
  `scripts/test_m5_user_bad_ud_stack.py` (E3-E) still pass unchanged with `CR0.NE`
  enabled for the app lifetime — no spurious `#MF`, no state leakage, no lost
  reclamation — and `python -m unittest tests.test_user_fault_policy
  tests.test_console_runner` passes.

## Limits

Only trusted compile-time ROMFS HKEX images in the opt-in shell. `#NM` (device not
available), `#XM`, `#AC`, XSAVE/AVX state, concurrent or preemptively switched FPU
contexts, arbitrary/external ELF authentication, SMP, UEFI, calibrated timer and
physical hardware remain OPEN and are not claimed. A `#MF` outside the guarded shell
still fail-stops the kernel by design. [M5 tracking issue #75](https://github.com/Eun-si123/html-kernel-os/issues/75).
