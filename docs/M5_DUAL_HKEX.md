# M5 dual-ROMFS HKEX — two independently loaded user programs

Local BIOS QEMU proof, opt-in, one CPU. This is a bounded runtime slice,
not a general process API, shell job control, untrusted-code sandbox,
physical PC or SMP claim.

## Contract

Build a trusted ROMFS containing `/dual-a.hke` and `/dual-b.hke`, each
using the existing relocation-free HKEX format (at most 4,064 code bytes).
The guest validates both immutable files before reserving either address
space or starting the timer. Missing or corrupted files reject the pair,
then return to the existing HTML kernel body without a user dispatch.
The two filenames are selected by the build-time ROMFS input, not a new
interactive shell command.

```sh
python3 scripts/build_boot.py --exception-idt --tss-ist --test-exit \
  --user-preempt-probe --dual-hkex --romfs-root /path/to/trusted-romfs \
  --out build/dual.iso
python3 scripts/test_m5_dual_hkex.py
```

The guest claims two independent six-frame spaces through the existing
owner manager. Four page-table frames and two code/stack frames per
task, 12 of the 16 pool pages total. The private PML4 inherits supervisor
mappings only; code is user-readable/executable and not writable; the
user stack is user RW/NX. Each task owns a static 16KiB kernel stack and
saved 15-GPR/IRET frame. A real x2APIC periodic interrupt alternates live
tasks, switches CR3 and TSS.RSP0, and expires each task independently on
its fourth verified IRQ. Counts are not calibrated time. No syscall
yield is required.

The separate DPL3 INT80 gate accepts the existing numeric ABI: enter
(0, argument 0x1234), unsigned report (2), signed report (4), exit
(1, code 0..255 after at least one accepted report). Up to eight reports
per task; no text/pointer ABI. A terminal syscall at code end can exit,
but no report may return past validated image bytes. Invalid syscall or
owned invalid IRQ frame retires only the current task. A genuine
#UD, #NM, #GP(error zero) or user #PF with supported error bits must have
the exact hardware frame on the appropriate RSP0/IST2 stack, active CR3,
CPL3 selectors and valid owner state before retirement; other faults are
fail-stop. Kernel faults are not swallowed.

Retirement switches away from the old address space before scrubbing and
returning all six frames, retains the peer's saved frame, and never
resumes the retired task. When both tasks retire, the timer is masked
and stopped, original CR3/RSP0 and main kernel stack are restored,
and the registry must be empty. The opt-in mode requires NX and sets
CR0.TS to deny unsaved floating-point execution; the real FNINIT #NM
control verifies that boundary. CR0 and EFER are restored and checked. As in the existing opt-in
preemption probe, the APIC/PIC configuration is not fully restored;
the timer is stopped and the remaining kernel body runs with IRQs disabled.
This is deliberately an integer-only trusted-image experiment. Full
FPU/XSAVE, FS/GS, signals, arbitrary CPU fault coverage, process creation
at runtime, interactive selection and scheduler/console integration
remain open.

Design references: [xv6 scheduling](https://mit-pdos.github.io/xv6-riscv-book/sched.html),
[xv6 traps](https://mit-pdos.github.io/xv6-riscv-book/trap.html), and
[Linux x86 extended state](https://docs.kernel.org/next/arch/x86/xstate.html).
HTMLK uses its existing direct IRQ return rather than xv6's scheduler
thread model; unsaved extended state is not advertised as supported.

## Evidence

The QEMU gate checks three normal two-image boots (separate reports and
exit 7/255), three boots with two nonyielding private-stack token loops
(exact alternating 1..4 IRQs for each, independent timeout and reclaim),
both offender slots for UD/GP/PF/NM, invalid syscall, EOF-report and
malformed saved RSP, live-peer survival for either offender, actual NX
stack instruction fetch and poisoned-RSP page faults on IST2, signed
minimum output and independent eight-report budgets, a C-emitted HKEX plus direct x86-64 HKEX on a direct
HTMLK kernel, missing/corrupted second-image preflight and incompatible
builder modes. Both tasks' exact output/retirement and final kernel output
are asserted. The existing M4-D1 CI entry also runs this gate. No
compiler changes or change to default boot.
