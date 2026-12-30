# M5-E3-N — non-executable private user stack

Merged main 1b95752 permitted execution of a one-byte RET routine written
to the app's own writable stack. Actual QEMU ran that routine and reported
2026. The M5 private stack was writable and executable despite the code
page being read-only.

The M5 loader now checks CPUID extended NX support, enables EFER.NXE if
needed and sets bit 63 only on the private stack leaf PTE. The loaded
code page stays read-only/executable, and the stack stays readable/writable.
Since #477 (2026-12-31) `user_enable_nx()` also forces `EFER.SCE`
(bit 0) clear for the whole Ring3 lifetime — `(EFER | NXE) & ~SCE`, read
back to confirm `NXE = 1` and `SCE = 0`, and fail closed with
`M5_C_EFER_NOT_ACTIVE` on mismatch — so a CPL3 `syscall`/`sysret` cannot
bypass the IDT gates when a firmware handoff left `SCE` set; the dual
batch does the same with `M5_DUAL_SCE_ACTIVE`. The exact previous EFER
setting is restored after the common trusted return restores the
supervisor address space (also when `SCE` was the only bit changed).
Other M4 paths are unchanged.

On a CPU advertising no NX, the loader retains the old executable-stack
behavior for compatibility; **that configuration has no NX guarantee**.
No new minimum CPU requirement is imposed. Real hardware, browser CPU
compatibility and physical boot remain unverified.

A stack instruction fetch on NX hardware produces actual #PF error 21
(P=1,U=1,I/D=1). Because its saved RIP is in the stack, the ordinary
code-RIP guard must not be weakened to accept it. A separate proof checks
the exact IST2 five-word frame and adjacent error word, selected live
task, six owned frames, current private CR3, trusted supervisor return,
CPL3 selectors and flags, exact error code and CR2 == RIP within the
private stack. It never dereferences the untrusted RIP/RSP, maps the
faulting page, or retries the instruction. Only the offending app retires.

## M5-E3-S — the rest of the out-of-image family (2026-12-12)

This gate covers the *fetch* of stack code while NX is active. The
complementary cases are owned by three new M5-E3-S proofs instead of a
widened code-RIP guard: a fault whose saved RIP is in the zero-filled
tail of the task's own executable code page (the tail is really
executable, see [M5-E3-S off-image gate](M5_USER_OFFIMAGE.md)), a refused
CPL3 instruction fetch (error 0x14/0x15 with RIP == CR2) aimed at an
unmapped private or supervisor address, and — only on a CPU that cannot
mark the private stack non-executable — a fault while executing bytes on
that stack, which is the `-nx` configuration described above. Every
property of this NX gate is unchanged, including its exact error word and
CR2 window, and the new proofs are tried only after it has rejected.

## Verification

```sh
python3 scripts/test_m5_user_nx_stack.py
python3 -m unittest tests.test_user_fault_policy -v
```

Actual QEMU: same stack routine succeeds with CPU model qemu64,-nx;
on NX-capable configurations, one no-timer and three x2APIC boots
interleave two true NX faults, healthy programs and timer termination.
The same script also proves the M5-E3-S out-of-image cases (code-page
tail #PF/#GP with valid and poisoned user RSP, refused fetch into the
supervisor half, and the executed stack UD2 on `-nx`) and the legacy
M5-C1 fail-stop.
Both UART and debugcon report exact recovery and reclamation counts.
Host GCC UBSan O0/O3 checks all 128 low error codes, stack boundaries,
wrong CR3/selectors, frame offsets, stale owner and unmatched RIP/CR2.
The existing code-RIP/data-fault checks are preserved.
This is a single-app stack protection feature, not general W^X,
full arbitrary-code security, SIMD isolation, or a hardware claim.
