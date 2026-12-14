# M5-D1 — actual UART `run` command launches ROMFS user code in Ring 3

**Status:** M5-D1 PR [#72](https://github.com/Eun-si123/html-kernel-os/pull/72) **merged into main** as `4bcc4ca`; exact-head GitHub Actions native test runs `45127468347` and `45127462226` and Gitleaks `45127465708` SUCCESS, plus local real BIOS QEMU PASS. Prerequisite M5-C1 PR #70 is merged as `4d3d735`. Post-merge main CI is verified separately. This is a **single trusted build-time embedded user executable** experiment; not a generic untrusted-program OS or broad hardware claim.

## Execution contract

- Build with `--exception-idt --tss-ist --romfs-run-console`. This is independent of existing `--romfs-console` (M5-B) and `--user-loader-probe` (M5-C1) modes; incompatible probes are rejected. Default kernel and public Boot Lab are unchanged.
- Reuse M5-A bounded ROMFS image and M5-C1 `HKEX` separate x86-64 machine-code builder. The kernel still receives actual characters from the QEMU 16550 COM1 hardware, not a simulated browser console. New `run /canonical/path` command is accepted only in the combined mode. The existing `ls`, `cat`, and `exit` retain their behavior; help also advertises `status` and `history` in combined mode.
- Before `run` enters Ring3, the trusted kernel copies at most 4KiB of ROMFS data into bounded kernel scratch and checks the HKEX header, size, entry and checksum. Bad path returns `M5_ERR_INVALID_PATH`; absent file returns `M5_ERR_NOT_FOUND`; existing but malformed file returns `M5_ERR_BAD_EXEC`. All are handled **without leaving the console**.
- After successful preflight the kernel rereads and revalidates the **actual immutable ROMFS bytes** inside M5-C1's user loader, creates a fresh user CR3 and user RO code/RW stack from existing M4-C1 helpers, and enters real CPU CPL3 using `iretq`. The separate program performs restricted `INT 0x80` syscalls, reports its own source-derived number, explicitly exits and reclaims all six owned physical frames. Debug output is mirrored to actual COM1 TX as well as port E9.
- The shell prints `M5_RUN_DONE` and another `M5_PROMPT>`. Running the same app twice creates and destroys two separate user execution contexts. `exit` then invokes original HTML-generated kernel logic, with a successful QEMU test exit 33.

## Proof

```sh
python3 -m unittest tests.test_m5_run_command tests.test_console_runner -v
python3 scripts/test_m5_interactive_run.py
python3 scripts/run_m5_console.py --with-user-program
```

`tests/test_m5_run_command.py` uses native GCC UBSan -O0/-O3 to reject noncanonical paths, malformed command spelling and traversal while retaining the older parser behavior. `scripts/test_m5_interactive_run.py` builds and actually boots x86-64 BIOS QEMU, sending live UART bytes into COM1: `help -> ls -> cat -> run missing -> run invalid text -> run traversal -> run invalid root -> overlong input -> run valid twice -> unknown -> exit`. The test separately checks COM1 UART TX user-program data, the independent byte-level source mutations (`2026 -> 2027` user assembly and edited HTML), idle/no-input guard, malformed `HKEX` integrity rejection with **continued shell operation**, and dangerous command-line combination rejection.

## Security and scope boundaries

- Only **trusted build-time** embedded apps are supported; FNV is a corruption check, **not** code authentication or a sandbox certification. If an otherwise well-formed app triggers a CPU fault or uses an unsupported syscall, current M5-C1 handler **fails stop** rather than recovering the console. The tests only claim recovery for **invalid paths / missing or damaged *files before execution***.
- No executable loader from host disks, no writable filesystem, no generic ELF/PE relocation, no arbitrary HTML-to-user-mode compilation, no copyin/copyout syscall API, no timeout preemption of user-loaded app, no FPU/FS-GS/SMP/UEFI/physical PC proof or production multi-process isolation.
- This closes the **bounded interactive proof** of one command-read-run-exit sequence, not the general M5-C2/M5-D runtime, trusted user ABI, broader reliability or the physical M6 milestone.


## Completed-run observability

Design references: [Linux wait(2)](https://man7.org/linux/man-pages/man2/waitpid.2.html)
and [FreeBSD wait(2)](https://man.freebsd.org/cgi/man.cgi?query=wait&sektion=2)
distinguish ordinary exit status from other termination causes.
[MIT xv6, section 9.4](https://mit-pdos.github.io/xv6-riscv-book/sleep.html)
describes preserving completion state until a waiting parent can collect it.
HTMLK currently runs one synchronous ROMFS program at a time, so this
feature deliberately preserves a small completed-run record rather than
inventing a concurrent process table or a POSIX wait ABI.

`status` prints the total number of completed runs and five mutually
exclusive outcomes: zero exit, nonzero exit, owned CPU fault, rejected
user syscall, and timer timeout. `history` prints the most recent eight
completed runs, oldest first, including the 64-bit session-local sequence,
outcome, exit code for normal exits only, and a copied canonical ROMFS path.
The existing output markers are unchanged. A missing file, malformed image,
invalid command or path cannot consume an entry or increment the counters.
The kernel publishes a record only when the existing loader returns to the
trusted console after restoring CR3 and reclaiming all six owned frames.
If recovery is not enabled and a kernel fault stops the system, no fictitious
completion is recorded. The sequence cannot wrap: saturation refuses a new
run before execution. The history is fixed-size kernel memory, not persistent
storage, a PID namespace, a running-process list, or user-writable state.

Example after one successful run and one owned CPU fault:

    M5_STATUS completed=2 ok=1 nonzero=0 fault=1 syscall=0 timeout=0
    M5_HISTORY_BEGIN count=2
    M5_HISTORY id=1 result=ok exit=0 path=/apps/hello.hke
    M5_HISTORY id=2 result=fault exit=- path=/apps/fault-ud.hke
    M5_HISTORY_END

Both commands are read-only and are absent from plain ROMFS-only consoles.
The parser/record host tests cover invalid results, copied path lifetime,
ring wrap, bounded lookup and test-seeded sequence saturation with UBSan
at -O0 and -O3. The existing mixed lifecycle stress gate checks empty
history, 24 real completions in each of three independent boots, exact
last-eight records, counters and invalid preflight exclusion on both
COM1 and debugcon. The existing exit-status gate checks records for
normal exits 0, 7 and 255 alongside faults, syscall rejection and timeout.
The old interactive profile still fails stop for unowned failures;
recovery depends on the explicit M5-E flags. No normal boot change,
compiler change, browser deployment, concurrent execution or hardware
verification is implied.


### Individual completed-run accounting

The `inspect ID` command looks up a retained completion using a canonical
nonzero decimal uint64 sequence (no signs, leading zeroes, overflow or
trailing arguments). It reports the same outcome/path/exit information
plus the actual accepted report count, number of successful owned-frame
releases and verified timer IRQ count. A missing or evicted record returns
`M5_ERR_RUN_NOT_RETAINED`; malformed IDs return
`M5_ERR_INVALID_RUN_ID`. Neither changes counters. Older `status` and
`history` output formats remain unchanged.

The trusted loader resets its accounting at each launch, counts successful
frame releases, obtains the existing report budget counter (or the
single-report flag), and snapshots the timer count only after the timer
stops and all owned frames are reclaimed. The console refuses incomplete
or inconsistent snapshots. Timer-disabled runs print `verified_irq_ticks=-`.
A normal nonyielding timeout with no reports records, for example:

    M5_INSPECT id=4 result=timeout exit=- reports=0 frames_reclaimed=6 verified_irq_ticks=4 path=/apps/spin.hke

The count is **not elapsed time**. The x2APIC timer is uncalibrated;
invalid but owned IRQ contexts can retire a task without increasing the
verified tick count. The frame count is released owned pages, not RSS,
peak memory or an OS-wide leak measurement. See
[Linux getrusage(2)](https://man7.org/linux/man-pages/man2/getrusage.2.html)
and [proc_pid_stat(5)](https://man7.org/linux/man-pages/man5/proc_pid_stat.5.html)
for the distinction between usage accounting and time units. No new
user syscall, calibrated CPU clock or concurrent process table is added.

Host tests cover lookup after wrap, invalid metrics, saturation and decimal
ID boundaries. The existing interactive, mixed-lifecycle and exit-status
QEMU gates check timer-disabled records, exact four-tick timeout records,
healthy runs after timeouts and rejection of evicted IDs on COM1 and
debugcon. The existing outcome markers and non-interactive parser remain
compatible.


The synchronous loader now uses the shared two-slot address-space ownership
manager described in [M4-D1/D2](M4_RING3_PREEMPT.md). Only one slot is used
by this console. Its owner registry persists across runs and must be idle
before re-entry; all six released physical pages are scrubbed after the
original CR3 is restored. The completion accounting records the manager's
successful release count. The older console commands and recovery ABI are
unchanged; this is groundwork for a later concurrent HKEX loader, not
concurrent execution in the M5 shell.
