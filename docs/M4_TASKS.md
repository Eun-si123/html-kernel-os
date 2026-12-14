# M4 Phase A — cooperative kernel task contexts

**Status: experimental implementation; verify evidence in PR/CI before promoting.**

This bounded x86-64 slice introduces two distinct ring-0 task stacks and
SysV AMD64 callee-saved register context switching. A fixed-state task model
enforces EMPTY -> READY -> RUNNING -> READY, WAITING, JOINING or DONE. An eight-entry
bounded FIFO (with at most four task IDs; two in the standalone probe) records READY tasks in order.
Creation and yield append to the FIFO; dispatch removes its head and
rejects a second RUNNING task. Every transition validates the queue/state
bijection and the single-running-task invariant. A FIFO round-robin dispatcher
runs two independent kernel tasks, three rounds each. The tasks preserve
stack-local tokens across actual stack switches, then both terminate. An
opt-in negative probe rejects duplicate creation, out-of-range task IDs,
restarting terminated tasks without explicit retirement, and invalid state
transitions. The explicit reap operation transitions DONE to EMPTY only
when no task is running. The opt-in negative probe then reaps task A,
clears its old saved stack pointer and reconstructs its stack on the
scheduler stack, and dispatches a fresh A context through the same FIFO.
The fresh context runs all three rounds and terminates again.

Run:

    python3 scripts/test_m4_tasks.py
    python3 scripts/build_boot.py --task-probe --out build/html-kernel-m4-tasks.iso

The QEMU oracle must observe alternating M4_TASK_A_0/B_0/.../A_2/B_2,
followed by M4_TASKS_DONE and then the HTML-derived kernel output.
The test also changes the HTML source and builds a distinct ISO, rejects
stale output, and compiles the pure C state model with GCC UBSan -O0/-O3.
The host model also checks FIFO wraparound, attempts to dispatch out of
order or while running, explicit reap/recreate and invalid metadata.
The negative trace contains `M4_TASK_REAP_READY`, three fresh A rounds
and `M4_TASK_REUSE_OK`; it is also checked with a directly emitted
HTMLK kernel and a linked-native-byte check. The combined PIT timer
and negative-task probe additionally proves IRQ-paced execution after
reap and stack reconstruction.
--task-negative-test requires --task-probe. Default images are unchanged.

**Not proven:** preemption, timer IRQs, ring 3, protected page tables,
syscalls, process exit policies, stack guards, FPU/FS/GS context, SMP, TSS.RSP0
for privilege return, general kernel heap, real hardware, or user-program
isolation. Both task stacks share the same privileged address space and
control CPU only at explicit yields. M4 milestone completion REQUIRES
independently running user tasks plus forbidden memory access rejection.

Next phases: B1 legacy real QEMU PIT/PIC IRQ0 delivery and cooperative
pacing (see [M4 PIT IRQ](M4_PIT_IRQ.md), opt-in/no-APIC only); B2 proper
x2APIC local timer and actual timer-driven ring-0 preemption (QEMU-only,
[M4-B2 proof](M4_X2APIC_PREEMPT.md)); C — ring-3
GDT/IDT syscall entry with TSS.RSP0, separate user mappings; D — negative
read/write privilege fault controls and safe task cleanup.


## Bounded kernel mailboxes and wakeup

Each task slot owns an eight-message u64 inbox. Only the
running task can send to a different ready, waiting or joining task.
Messages queued for a joining task do not wake its exit wait. Full inboxes
reject writes; receive removes the oldest value, and empty receives leave
the output unchanged. Explicit wait is valid only with an empty inbox.
Sending to a waiting receiver queues the value and appends the receiver
to the ready FIFO exactly once. Completion discards unread messages;
reaping and rebuilding a task cannot revive them. A waiting task is not
runnable, and an all-waiting system is not mistaken for completion.

The negative-task probe rebuilds both contexts, runs a real blocking
receive on one stack, fills its mailbox from the other stack, rejects
overflow, consumes all eight values in order, blocks again, exchanges an
acknowledgement and retires both tasks. The full trace is checked with
generated C, directly emitted HTMLK kernel code, and PIT IRQ pacing.
The host model tests FIFO wraparound with 32 bidirectional exchanges,
invalid endpoints/states, null outputs, unread-message cleanup, deadlock
recognition and corrupt mailbox metadata at -O0 and -O3 with UBSan.

The separate heap probe uses the same cooperative scheduler, with a
producer and a worker consuming actual heap-backed work values (see
[M3 kernel heap](M3_KERNEL_HEAP.md)). The standalone task and PIT
profiles use static 8KiB stacks. The heap-worker profile instead
allocates two 3,968-byte stacks from the heap, rolls back partial
allocation on exhaustion and releases both after retirement.
Both profiles use software boundary sentinels and saved-stack range
checks around dispatch; these are not hardware guard pages.
Host tests check the initial switch frame, alignment, invalid
addresses, every sentinel word and reinitialization. The heap-worker
guest additionally rejects a corrupt ready context through the
dispatcher, checks actual task-local addresses and confirms complete
frame reclamation. These are trusted single-CPU kernel
messages, not a user-mode IPC ABI, concurrent queue or asynchronous
interrupt wakeup. No new preemption policy, hardware stack guard or
normal-boot change is implied.

## Four-slot cooperative lifecycle

The same state model supports a selected capacity of 1..4 at
initialization; existing task/PIT probes continue to use two. A
nonzero handle encodes generation times four plus slot ID. Creation
increments the generation, reap retains it, and a saturated slot is
retired. Handles are scoped to one initialized scheduler lifetime;
they are not authenticated capabilities or globally unique IDs.
The raw slot APIs remain internal to the trusted kernel.

A running task may join a different live handle, entering JOINING
until the target exits or is cancelled. Already-DONE targets need
no switch. Cycle detection traverses bounded join dependencies.
Completion wakes each joiner once; results distinguish normal exit
and cancellation, and the target cannot be reaped while any joiner
has an outstanding result. Cancelling a suspended READY, WAITING or
JOINING task removes its queue/dependency state and wakes its joiners.
Cancellation is scheduler-only (no running task) and never unwinds
or resumes the cancelled stack. Resource cleanup beyond the model
and stack is the trusted caller's responsibility. Schedule status
distinguishes invalid, runnable, running, idle and stalled states;
stalled does not imply a general proof of a deadlock in an OS with
external wake sources.

Host tests exercise four slots, stale handles after reuse, multiple
joiners, already-completed joins, cycle rejection, corrupted cycles,
cancellation in all suspended states, pending messages and generation
saturation. The real heap probe uses four separate dynamic stacks,
demonstrates partial-allocation rollback after three allocations,
rejects a join cycle, observes no runnable task, explicitly cancels
one suspended context, delivers the join results, wakes the remaining
mailbox receiver, and reaps/recreates the cancelled slot with a new
generation and rebuilt stack. Both heap profiles require exact
frame reclamation. The probe deliberately chooses a known victim;
there is no automatic arbitrary deadlock victim selection, general
process cancellation, user IPC, SMP or dynamically unbounded task count.


The separate VM-only guarded stack scenario uses the same dispatcher
with four dedicated 4KiB stack frames and unmapped lower guard pages.
It proves allocation rollback, real stack switches, token preservation,
scrubbing and frame return. The explicit guard-write and boundary-PUSH
fault images require a genuine CPU #PF; the PUSH image uses the existing
independent IST2 exception stack. This is fail-stop protection, not
kernel fault recovery. See [M3 VM heap](M3_KERNEL_HEAP_VM.md) for the
exact proof contract. Existing heap-backed and static tasks retain
their software boundary checks.
