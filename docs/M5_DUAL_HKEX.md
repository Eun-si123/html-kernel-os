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
The fixed-probe filenames are selected by the build-time ROMFS input;
the later dual-console profile also permits interactive selection.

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
#DE, #DB, #UD, #NM (plus #MF under the opt-in FX build), a #GP carrying one
of the three architected CPL3 error words (0, a legacy 16-bit segment
selector with EXT=0/IDT=0 and any TI/index — including LDT index 0, TI=1
selector `0x4`–`0x7`, which the CPU reports as word `0x0004` — or a
CPL3 `int n` IDT gate index `vector*8+2`), a CPL3 #SS with **error word 0
only** (vector 12 — the real-hardware/KVM delivery for a non-canonical
RSP/RBP stack reference, which QEMU TCG misreports as #GP(0), QEMU issues
#928/#4205; PR #530) or a user #PF with supported error
bits must have the exact hardware frame on the appropriate RSP0/IST2 stack,
active CR3, CPL3 selectors and valid owner state before retirement; other
faults are fail-stop. Kernel faults are not swallowed.

The retirement RFLAGS proof (`htmlk_m5_user_retire_rflags_inline()` in
`boot/user_fault_policy.h`, shared with the single-user shell) requires
reserved bit 1 and IOPL 0 and VM 0 (dual callers also require IF), but admits
NT (bit 14): CPL3 `POPFQ` can set NT, so `pushfq; orq $0x4000,(%rsp); popfq;
ud2` is self-inflicted user state. The INT80/IRQ provenance check
(`frame_owned`) and the single-shell bad-syscall retirement gate use the same
predicate. Retirement is not resumption: the CPL3 resumption paths share the
strict resume predicate `htmlk_m5_user_resume_rflags_inline(flags,
expected_if)`, which requires reserved bit 1 set, IF (bit 9) equal to
`expected_if`, and IOPL (bits 12-13), NT (bit 14) and VM (bit 17) clear, leaving
other flag bits unrestricted. Dual HKEX `resumable` (`flags_valid()`), the
x2APIC timeout frame validator and the M4-D preempt frame guard pass
`expected_if=true`; the single-shell `HTMLK_M5_USER_LOADER` INT 0x80 resume
gate passes `true` only in the `HTMLK_M5_USER_TIMEOUT` build and `false`
otherwise, because its CPL3 entry uses `RFLAGS=0x2` (IF=0) without the timeout
build and `0x202` with it (`boot/user_entry.S`). A non-resumable frame is
retired by its owning gate, never resumed, but only when it passes that
gate's retirement checks (the retirement RFLAGS proof above, frame position,
selectors and ownership): a frame that fails them — for example `IOPL!=0`,
`VM=1` or reserved bit 1 clear — is fail-stop, not retired, like the other
non-retired faults above (the M4-D preempt IRQ handler fail-stops on any
frame its guard rejects). Before this rule an NT=1 fault
fail-stopped the whole batch (`M3_EXCEPTION V=06`, exit 45) and an NT=1
syscall or timer tick failed it as a forged origin (`M5_DUAL_SYSCALL_ORIGIN` /
`M5_DUAL_IRQ_ORIGIN`, exit 57); the healthy peer never ran. An NT=1 task that
reaches a syscall or timer tick is retired (`syscall=` / `bad-frame=0`) rather
than resumed; `scripts/test_m5_dual_hkex.py` pins the `nt-*` offenders in both
slots.

Exception entry now clears `RFLAGS.DF`. x86 does not clear DF on exception
delivery and GCC's `interrupt` handlers emit no `cld` in their prologue, so a
CPL3 `std` followed by a fault (`std; ud2`, `#DE`, `#PF`, or `int3` #GP) reached
kernel C with DF=1 and GCC `-O2` `rep stosq` could zero backwards through
`tasks[]`, `old_cr3` or `old_rsp0` in `finish_inactive()`. Every `vector_*`
handler in `boot/exception_idt.c` now runs `cld` first (`df_clear()`), the
kernel-return paths `htmlk_m4_user_return` (`boot/user_entry.S`) and
`.Ld1_done` (`boot/user_preempt_switch.S`) clear DF after `cli`, and
`scripts/build_boot.py` adds `-mcld` before compiler-emitted string
instructions. `scripts/test_m5_dual_hkex.py` pins `df-ud`, `df-de`, `df-pf`
and `df-int3` in both slots plus a live-peer `std; ud2` retirement.

#SS (vector 12) is an error-code exception with the same `RSP0-48` error word /
`RSP0-40` five-word IRET frame layout as #GP. `htmlk_m5_dual_fault_error()`
admits only `vector == 12 && error == 0` (via
`htmlk_m5_ss_user_error_inline()`; `#SS` is not in the no-error-code vector
list), and the existing `top(id)-40` frame check applies unchanged. Any nonzero
#SS error word — including the #GP selector and IDT words — and any CPL0
origin stay fail-stop. Host UBSan policy tests
(`tests/native/test_m5_dual_policy.c`, exhaustive 256×256 vector×error matrix)
verify that only vector 12 error 0 is admitted. QEMU TCG cannot raise #SS(0)
for a non-canonical RSP/RBP reference (it raises #GP(0), issues #928/#4205), so
existing QEMU dual probes remain regression-only on that #GP(0) path and
KVM/physical-hardware #SS(0) delivery is NOT RUN (no `/dev/kvm`).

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
FPU/XSAVE, FS/GS, signals, arbitrary CPU fault coverage, general process creation, asynchronous interactive control and broader
scheduler integration remain open (see later bounded runtime sections).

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


## Interactive single and paired launches

The opt-in `--dual-console` flag (requires `--dual-hkex`) starts the
existing real UART console instead of automatically running the two fixed
ROMFS paths. It shares the numeric-only dual scheduler, not the legacy
single-program loader's expanded text ABI. The console supports:

    run /app.hke
    runpair /app-a.hke /app-b.hke
    status
    history
    inspect 1

Both paths are canonical ROMFS names, each at most 63 bytes; this profile
uses a 144-byte line buffer. Repeated paths mean independent processes,
not shared address spaces. Both images must pass preflight before either
is dispatched. Missing or malformed images reject the whole request
without consuming any completion IDs. The console remains synchronous:
it accepts the next command after all jobs in the current request retire.

The resource manager retains its generation/ownership lifetime across
requests, checks that the preceding registry is idle, and clears only
per-run state. Each retirement snapshots the real exit reason, accepted
report count, verified timer deliveries and successfully released frames.
The console commits records in actual completion order after the batch
returns, preserving the existing eight-record history and cumulative
status format. It reserves enough sequence space before executing a batch.

The timer is masked and stopped between requests. Before arming a new
timer, the scheduler checks the vector 0x40 IRR bit; if a preceding
request left a pending vector, its first delivery is acknowledged on
the trusted user-entry stack without charging a new task, then the
timer is armed. The kernel does not briefly enable IRQs on its main
stack. The repeated-run tests verify budgets; they do not force a
pending-vector race in every boot. A separate local instrumented copy
of this candidate generated an actual pending vector by starting a
short one-shot timer with IF=0, waiting for the IRR bit, and stopping
the timer before the unmodified drain decision. All 15 batch entries
drained the real vector exactly once and all 27 completion records
still matched. That instrumentation is not included in the runtime or CI. APIC/PIC configuration is still not
fully restored. No background shell, shell kill or shell wait command is implied.

Example build (use trusted, prebuilt numeric HKEX files in the ROMFS):

    python3 scripts/build_boot.py --exception-idt --tss-ist --test-exit --user-preempt-probe --dual-hkex --dual-console --romfs-root /path/to/romfs --out build/dual-console.iso

The dedicated UART gate `python3 scripts/test_m5_dual_console.py`
runs three boots with five repeated single/pair requests each, nine
completions per boot, independent duplicate-image runs, invalid batch
rejection, a fault with a live peer, timeout accounting, native HTMLK
execution, history eviction and matching COM1/debugcon records. An idle
boot proves the mode does not auto-dispatch. The existing M4-D1 CI gate
invokes it without changing the workflow. Host O0/O3 UBSan parser checks
exercise both legacy and dual modes including maximum-length path pairs.


## Runtime process lifecycle and numeric IPC

The dual runtime now permits user-mode process creation after the initial
dispatch. There remain at most two resident spaces and 12 of 16 owned
physical pages in use. A synchronous batch may start at most eight
processes in total (including initial launches); once all eight have been
started, further spawn requests fail. The ROMFS catalog is immutable.
The new console `catalog` command lists its zero-based indices and paths
(including non-executable files). A process selects an index, never passes
a raw user pointer or arbitrary machine-code buffer. A prospective child
must be a valid HKEX and its slot must be free before allocation.
A replacement gets a fresh generation handle; retired memory is scrubbed
before release and the reused kernel stack and inbox are cleared.

The following experimental INT80 ABI is declared in
`boot/user_runtime_abi.h`. All calls require the original successful enter
call and a valid resumable user frame. These selectors are not yet exposed
through HTMLK source-language syntax. RAX selects the call; inputs are
registers only. Successful receives set RDX, and successful waits set RDX
and RSI. Other register contents are preserved.

| RAX | Operation | Arguments | Result |
| --- | --- | --- | --- |
| 16 | self | none | RAX = own nonzero generation handle |
| 17 | peer | none | RAX = live peer handle, or 0 |
| 18 | spawn | RDI = ROMFS index | RAX = child handle, or 0 on rejection |
| 19 | send | RDI = live peer handle, RSI = u64 payload | RAX = 0 success, 1 invalid peer, 2 full |
| 20 | receive | none | RAX = 0 success (RDX payload), 2 empty |
| 21 | yield | none | RAX = 0; switch if peer runnable |
| 22 | wait child | RDI = child handle | RAX = 0 collected, 1 invalid/already collected, 2 would stall |
| 23 | cancel child | RDI = live child handle | RAX = 0 success, 1 invalid/not own child |
| 24 | receive wait | none | RAX = 0 message, 1 peer absent/closed, 2 would stall |

Wait returns outcome in RDX (0 normal zero exit, 1 nonzero exit,
2 fault, 3 invalid syscall, 4 timeout, 5 cancelled) and exit code
in RSI (zero for non-normal terminations). An already completed child
can be collected once, even after its physical slot is reused. A live
child can be waited on only if runnable. Waiting switches directly to
the child's saved user context, without consuming the waiting parent's
IRQ budget. Child retirement wakes a waiting parent. A parent may
cancel its own live but inactive child, including a blocked child;
it cannot cancel an unrelated peer, itself or a stale handle.
Cancellation scrubs and releases the child's pages before publishing
a completion. A parent that exits does not implicitly cancel its
child; uncollected results remain available for console accounting
until the batch finishes.

Each live slot owns an eight-u64 FIFO. Send either queues a value or
delivers directly to a waiting receiver's saved RDX and wakes it.
Receive pops in order, and receive-wait blocks only if a runnable peer
exists. A dying peer wakes a receiver with status 1; if a call would
leave both tasks blocked it returns status 2. These are deliberately
bounded progress rules for two slots, not general deadlock detection
or POSIX IPC. The messages have no authenticated sender metadata or
access-control domain beyond the live peer and trusted batch.

Completion records contain the original immutable ROMFS path and
generation handle rather than a mutable slot identity. The console
reserves eight completion IDs before launch, then records every
completion (including dynamically created children and cancellations)
in actual retirement order. The dual-mode status line adds
`cancelled=N`; the legacy single-run console keeps its old status
format. Existing eight-record retention remains unchanged. The shell
still waits for the entire batch, including orphaned children, before
accepting another command. There is no shell background job control,
POSIX fork/exec, signals, global PID namespace, arbitrary user memory
sharing, or general extended-state support (see the optional legacy FX-state profile below).

References: [Linux wait(2)](https://man7.org/linux/man-pages/man2/waitpid.2.html)
and [mq_send(3)](https://man7.org/linux/man-pages/man3/mq_send.3.html).
The design borrows separation of completion and resource lifetime and
the explicit full/empty outcome, not Linux syscall numbers or semantics.

The real UART/QEMU gate `python3 scripts/test_m5_runtime_lifecycle.py`
runs seven independent boots. Three execute two batches each with one
parent and seven dynamically created children, verifying actual
full-width IPC, queue-full rejection, blocked parent/receiver wakeup,
wrong-parent and stale-handle rejection, cancellation, batch cap,
completion order and history wrap. Four additional boots check
retained child results across reuse, timeout wakeup, two-sided receive
wait without a runnable deadlock, peer closure, orphan/descendant
execution, FIFO payload ordering and repeated queue use. Every
completion asserts six successfully reclaimed frames and exact
COM1/debugcon outcome records, and the runtime's own end-of-batch
invariant (`M5_DUAL_ALL_RECLAIMED`: both slots retired, registry empty,
original CR3/RSP0/kernel stack restored) must appear once per batch.
The gate is wired into the existing M4-D1 CI script.

The two-sided empty-wait case no longer assumes a launch order. Both
programs accept either outcome of a blocking receive on an empty queue
and print an outcome-specific value, and the boot runs two launch
batches: one where the first slot receives immediately and one where it
yields once first. Each batch therefore reaches a different real
interleaving, and the check reads the task ids out of the log to require
that the slot reported as blocking (`wait-message`) is the same slot the
peer closure wakes (`peer-closed`) and that its printed value is the
one only that outcome can produce. A run where every batch schedules the
same slot first fails on the interleaving assertion instead of passing
as an assumed order.

## Opt-in legacy floating-point and FS/GS contexts

The separate `--dual-fxstate` option requires the dual HKEX mode and
hardware CPUID support for x87, FXSR, SSE2 and FSGSBASE. Default dual
execution remains integer-only. The new profile refuses a preexisting
enabled OSXSAVE or protection-key state and AMD fast FXSAVE, rather
than silently discarding unrepresented state. It enables the legacy
FXSR/SSE controls and FSGSBASE, clears CR0.EM/TS, and saves the original
kernel FX state, FS/GS selectors and bases. It deliberately leaves
OSXSAVE disabled, so AVX/YMM/ZMM are not supported.

Every resident slot owns a 16-byte-aligned 512-byte FXSAVE64 image and
FS/GS selectors and 64-bit bases. The image starts with zero registers,
empty x87 tags, control word 037f and MXCSR 1f80. On a real timer or
syscall context switch, the outgoing live slot is saved before the
incoming slot is restored. Segment selectors are restored before their
bases. Cancelled and retired slots are cleared; dynamically spawned
children get pristine state, not inherited registers. Kernel code is
compiled general-regs-only and does not use FS/GS-relative data or
SWAPGS. This is not a general kernel TLS or XSAVE implementation.

After the last task retires, kernel FX state, selectors and bases are
restored and read back (defined x87 control/status/tag fields, occupied
x87 data registers, MXCSR and all 256 XMM bytes). CR0 and CR4 are
restored and checked. The same exact owned-frame fault path also
accepts genuine x87 #MF in this optional mode. The original integer
mode still rejects floating-point instructions with #NM. Since #477
(2026-12-31) `htmlk_fxstate_begin()` keeps `CR4.OSXMMEXCPT` (bit 10)
clear — with a CR4 readback that fails closed if the bit cannot be kept
clear — so an unmasked SIMD exception is delivered as `#UD` (vector 6)
and retired for the owning task by the dual fault policy, matching the
single-user shell, instead of the fail-stop `#XM` (vector 19) the bit
previously enabled. TCG never raises `#XM` (a divide-by-zero with MXCSR
mask cleared runs through to its `ud2` sentinel and retires as `#UD`),
the current account lacks read/write access to /dev/kvm, and real
`#XM` delivery was not exercised, so no real-hardware `#XM` recovery or
KVM/bare-metal claim is made.

```sh
python3 scripts/test_m5_fxstate.py
```

The dedicated real-QEMU gate verifies two repeated pairs with distinct
values in **all 16 full-width XMM registers**, two occupied x87 stack
entries, x87 control word, MXCSR and FS/GS selectors and bases; the same
checks under nonyielding alternating timer IRQs; dynamic child creation
with pristine state and parent restoration after blocking wait; a live
child that had already set its own XMM0, FS base and x87 entry is
cancelled, after which a new generation in the freed slot must still
enter pristine and the parent re-checks its own XMM15, FS base, x87
control word, MXCSR and both occupied x87 entries after the child's
yield, the cancel, the respawn and the wait — both sides read their own
registers and print a value only when every check held, so this oracle
is not a log marker; actual
#MF isolation; AVX instruction rejection on the max CPU model without
a trailing #UD instruction that could falsely pass the oracle; and
unsupported CPU/incompatible builder rejection. A healthy peer retains
its state across each tested offender retirement. The cancellation case
was checked against an intentionally leaking scratch build of the same
sources (cancel retirement and reused-slot preparation both skip the FX
image clear): the next generation faulted (`fault=6`) on its own entry
checks and the waiting parent faulted on the wrong wait outcome, so the
case fails when the clearing it claims is removed. This gate joins the
existing M4-D1 test script, without workflow changes. No benchmark or
full SIMD/AVX/physical-machine coverage is implied.

Design references: [Linux FS/GS usage](https://www.kernel.org/doc/html/v6.14/arch/x86/x86_64/fsgs.html)
and [Intel architecture manuals](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-sdm.html).
