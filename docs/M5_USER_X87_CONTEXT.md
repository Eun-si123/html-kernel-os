# M5-E3-L — fresh legacy x87 context at M5 app entry

On main 467d013, two independent real CPL3 HKEX programs ran in BIOS
QEMU. The first executed FLD1 and exited; the second observed nonzero
x87 TOP and reported failure (0). This is actual cross-program legacy
floating-point state retention. A separate SSE probe generated #UD in
the baseline QEMU configuration: SSE is not enabled by this change.

In the existing single-active-app M5 loader, when CR0.EM and CR0.TS are
both clear, save the supervisor's 108-byte legacy x87 environment and
register state using FNSAVE before entering CPL3. Explicitly overwrite
all eight physical x87 registers with zero before FNINIT marks them
empty. On the common trusted return path after exit, fault or timeout,
FNCLEX discards pending user exceptions before FRSTOR reloads the saved
legacy state. All current kernel C/interrupt code uses
-mgeneral-regs-only. No kernel FP arithmetic, CR0/CR4 feature enabling,
or new language floating-point type is introduced.

The legacy FNSAVE format is not full 64-bit extended CPU context
(in particular it does not preserve full-width FIP/FDP). This does not
claim a general kernel FPU ABI. If EM or TS is set, the loader does not
execute x87 management instructions; unsupported-device fault handling
is unchanged. The app lifetime now also sets `CR0.NE|MP` so that a
caller-unmasked x87 error becomes a real, guardable `#MF` instead of
being silently ignored; see the M5-E3-Q section below. SSE/AVX, MXCSR,
XSAVE, FS/GS, `#NM`, concurrent/preemptively switched app contexts,
arbitrary-code security, browser and physical hardware remain separate
gates.

## Reproduction

```sh
python3 scripts/test_m5_user_x87_context.py
```

Actual CPL3 independently dirties the x87 control word and eight
physical registers, then exits, faults with UD2, or spins until the
existing hardware timer expires. Another program inspects its own
108-byte FNSAVE image, checking default control/status/tag fields and
all 80 register-data bytes. A pending-exception-producing user sequence
also exercises the common return. The test never prints register
contents. It verifies the exact success/error/reclamation counts in
real UART and E9 and clean shell exit on one no-timer and three timed
QEMU boots. No-timer defaults and reserved builder ROMFS paths remain
unchanged. Exact CI and physical hardware are separate evidence gates.

## M5-E3-Q — unmasked x87 error becomes a guarded #MF (2026-12-12)

This gate keeps every E3-L state-isolation property and adds the missing
error path. The handoff leaves `CR0.NE` clear (a loaded task's `SMSW`
reports `0x11`), so an unmasked x87 exception previously neither trapped
nor changed control flow: the task continued with a wrong result. The
loader now sets `CR0.NE|MP` for the app lifetime and restores the exact
previous `CR0` with a read-back check on every return path, so a
caller-unmasked error is delivered as real vector 16 (`#MF`) and is
retired as an owned task (`M5_E_USER_MF`, or
`M5_E3_USER_MF_BAD_RSP_RETIRED` when the saved user RSP was destroyed)
instead of killing the shell. A program that leaves a *pending* error and
never executes another x87/`WAIT` instruction still exits normally, so
the E3-L pending-exception return case is unchanged. Full scope,
reproduction and evidence: [M5-E3-Q #MF gate](M5_USER_BAD_MF.md).
