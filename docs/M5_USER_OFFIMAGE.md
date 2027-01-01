# M5-E3-S — owned CPL3 control transfers outside the verified image

**Scope:** trusted, explicitly loaded bounded HKEX program in the opt-in native Ring3
shell (`--user-fault-recover`, with or without `--user-timeout`). Local BIOS QEMU and
host GCC UBSan PASS; exact PR-head GitHub CI/Gitleaks and final merge are separate
gates. M6 physical hardware NOT RUN. Not an untrusted-binary sandbox.

## Reproduced before patch

The M5-E guards have always required the saved RIP to lie **inside** the verified HKEX
image (`rip - HTMLK_M4_USER_BASE < code_bytes`). That bound is a *content* property of
the image, not an ownership property of the task, and a CPL3 task can transfer control
outside it. Every program below was a trusted ROMFS image that made the first syscall
handshake and then branched out of its own image. Each one destroyed the whole UART
kernel in real BIOS QEMU (exit **45**, no prompt, no reclamation):

| program | actual CPU fault | debugcon | outcome |
| --- | --- | --- | --- |
| `tail`: `RAX=0`, `jmp` into the zero-filled tail of its own code page | **#PF** vector `0E` | `M3_RIP=0x40000000003B`, `M3_ERROR=0x4`, `M3_CR2=0x0` | exit 45 |
| same with `xorq %rsp,%rsp` first | **#PF** vector `0E` | `M3_RIP=0x40000000003E`, `M3_ERROR=0x4` | exit 45 |
| `gptail`: non-canonical data address in the same tail bytes | **#GP** vector `0D` | `M3_RIP=0x400000000042`, `M3_ERROR=0x0` | exit 45 |
| `fetch`: `jmp 0xffff800000000000` | **#PF** vector `0E` | `M3_RIP=0xFFFF800000000000`, `M3_ERROR=0x14`, `M3_CR2=0xFFFF800000000000` | exit 45 |
| same with `xorq %rsp,%rsp` first | **#PF** vector `0E` | `M3_RIP=0xFFFF800000000000`, `M3_ERROR=0x14` | exit 45 |
| `supfetch`: `jmp 0xffffffff80000000` (present supervisor page) | **#PF** vector `0E` | `M3_RIP=0xFFFFFFFF80000000`, `M3_ERROR=0x15` | exit 45 |
| `stackud` on `-cpu qemu64,-nx`: `UD2` written to the own writable stack and executed | **#UD** vector `06` | `M3_RIP=0x400000001FD0` (private stack page) | exit 45 |
| `tail4095`: `jmp` to the last byte of the code page (`0x0FFF`, `0x00`), ModRM fetched from the next (NX stack) page | **#PF** vector `0E` | `M3_RIP=0x400000000FFF`, `M3_ERROR=0x15`, `M3_CR2=0x400000001000` (`RIP != CR2`) | exit 45 |
| `irettf`: TF=1 armed through `IRETQ`, `00 00` at offset `0x0FFE` completes, trap saves post-instruction RIP | **#DB** vector `01` | `M3_RIP=0x400000001000` (one past the code page) | exit 45 |
| `stackend-bp` on `-cpu qemu64,-nx`: `INT3` (`0xCC`) in the last byte of the executable stack page | **#BP** vector `03` | `M3_RIP=0x400000002000` = `STACK` (one past the stack page) | exit 45 |

Two architectural facts make this a real defect rather than a synthetic one:

1. **The code page is executable as a whole.** The verified image occupies the head of
   one read-only RX page and the loader zero-fills the remainder
   (`boot/user_probe.c` copies `code_bytes` then zeroes the page). The CPU does not know
   `code_bytes`, so a CPL3 branch into the tail really fetches and executes those bytes
   (`0x00 0x00` is `add %al,(%rax)`), and the resulting data fault or `#GP` is raised
   with a saved RIP outside the image.
2. **A refused instruction fetch is self-inflicted.** A CPL3 branch to an unmapped
   private address or to the supervisor half faults on the fetch itself (error word
   `0x14` not present, `0x15` present but supervisor/non-executable, RIP == CR2). No
   data address is touched. On a CPU without NX the private stack page is executable
   too, so the same holds for code written onto the stack. Two page-boundary
   artefacts of the same ownership rule also killed the shell: an instruction that
   starts on the last bytes of an executable page and fetches its ModRM/immediate
   from the next page reports `RIP` at the instruction start and `CR2` at the first
   byte of the next page (`RIP != CR2`, error `0x14`/`0x15`), and trap-class
   `#DB`/`#BP` save the *post-instruction* `RIP`, which can be exactly one past the
   executable code page (`BASE+4096`) or the no-NX executable stack page (`STACK`).

The strict and bad-user-RSP gates both reject any out-of-image RIP (deliberately — that
is how they prove the fault came from the verified image), and the dedicated NX-stack
gate only owns `#PF` error `0x15` whose CR2 is inside the private stack page. Everything
else fell through to `panic()`, so one offending task killed the live shell — the exact
failure mode M5-E exists to prevent.

## Change

These gates are additive: the strict in-image RIP bound and the bad-user-RSP proofs
are unchanged, and the page-boundary forms below only extend the out-of-image gates
with the exact architectural address relation the CPU produces.

- `boot/user_fault_policy.{h,c}`: new pure predicates and owner proofs.
  - `htmlk_m5_code_tail_rip()` — exactly the tail of the owned code page,
    `[base+code_bytes, base+4096)`. In-image RIPs stay with the existing gates; no
    address outside the code page is ever admitted.
  - `htmlk_m5_exec_stack_rip()` — the private stack page
    `[STACK-4096, STACK)`, admitted **only** when the CPU cannot mark it non-executable
    (no NX). With NX the fetch faults first and the existing NX-stack gate owns it.
  - `htmlk_m5_refused_user_fetch()` — exactly error `0x14`/`0x15` with saved `RIP == CR2`
    (the fetch address itself); no reserved-bit form and no data-fault error.
  - `htmlk_m5_spanning_user_fetch()` — a page-spanning instruction fetch: error
    `0x14`/`0x15`, `RIP` an owned executable user byte (code tail or no-NX stack),
    and `CR2` the first byte of the immediately following page at most 14 bytes
    ahead of `RIP` (the refused byte is the last byte of a ≤15-byte instruction).
    Far-away, backwards, same-page and non-fetch forms stay rejected.
  - `htmlk_m5_offimage_noerr_owned()` now takes the vector: out-of-image executable
    RIP as before, plus for **trap-class vectors 1/3 only** the exact one-past-page
    address (`BASE+4096` when `RIP-1` is in the code tail, `STACK` when `RIP-1` is
    in the no-NX executable stack page). Fault-class vectors 0/6/16 and every other
    vector still reject one-past-page RIPs.
  - `htmlk_m5_offimage_gp_owned()`,
    `htmlk_m5_offimage_pf_owned()` — the same exact `TSS.RSP0`/`IST2` frame positions,
    error-word positions, CPL3 selectors, RFLAGS restrictions, live-owner state, six
    owned frames, active private CR3 and trusted supervisor return as the bad-user-RSP
    gates, plus one out-of-image executable RIP (or the spanning fetch admitted by
    `htmlk_m5_spanning_user_fetch()`). **The saved user RSP is not inspected
    and never dereferenced**, because these transfers fault just as easily with a valid
    stack as with a poisoned one.
- `boot/user_probe.c`: `htmlk_m5_accept_offimage_noerr()` (no-error-code vectors
  0/1/3/6/16 only), `htmlk_m5_accept_offimage_gp()` and
  `htmlk_m5_accept_offimage_pf()`. Each is tried **after** the strict and bad-user-RSP
  proofs of its vector have rejected, so the existing vector markers keep their exact
  meaning. New markers: `M5_E3_USER_OFFIMAGE_EXEC_RETIRED`,
  `M5_E3_USER_OFFIMAGE_GP_RETIRED`, `M5_E3_USER_OFFIMAGE_PF_RETIRED`,
  `M5_E3_USER_OFFIMAGE_FETCH_RETIRED` (also used for the page-spanning fetch).
- `boot/exception_idt.c`: the new proof is tried last in vectors 0, 1, 3, 6, 13, 14 and
  16, inside `HTMLK_M5_USER_FAULT_RECOVER` only. Every other vector, every kernel-origin
  (`CS & 3 == 0`) frame and every non-opt-in build keeps the original fail-stop `panic()`.

## Evidence (local, real BIOS QEMU + host UBSan)

- `scripts/test_m5_user_nx_stack.py` (already in `Validate prototype`) now runs the whole
  family. Per boot: the existing NX stack fetch denial, **code-tail `#PF` with a valid and
  with a poisoned user RSP** (`M5_E3_USER_OFFIMAGE_PF_RETIRED` ×2), **code-tail `#GP`**
  (`M5_E3_USER_OFFIMAGE_GP_RETIRED`), and a **refused fetch into the supervisor half**
  (`M5_E3_USER_OFFIMAGE_FETCH_RETIRED`), each followed by a healthy `/apps/hello.hke`.
  Asserted per boot: 5 fault retirements, 5 six-frame reclamations, 5 healthy re-runs,
  no `M3_EXCEPTION`, and the shell still ending with `M5_CONSOLE_EXIT`. A second
  ROMFS/ISO pair runs the page-boundary family: **`tail4095`** (valid and poisoned RSP)
  and **`irettf`** (valid and poisoned RSP) each retire through the off-image gate
  (`M5_E3_USER_OFFIMAGE_FETCH_RETIRED` ×2, `M5_E3_USER_OFFIMAGE_EXEC_RETIRED` ×2) with
  a healthy rerun after each, in both untimed and timed builds. The same script boots one
  no-timer image on `-cpu qemu64,-nx`, where the private stack really is executable: the
  RET routine on the stack still runs (a real `2026` report) and the stack-resident
  `UD2` retires through `M5_E3_USER_OFFIMAGE_EXEC_RETIRED` instead of killing the shell;
  its `-nx` syscall root also runs **`stackend-bp`** (`INT3` in the last stack byte,
  `RIP = STACK`), which retires through the same off-image exec marker. Three x2APIC
  boots repeat each timed variant.
- `tests/native/test_user_fault_policy.c` (host, `-O0`/`-O3`, `-fsanitize=undefined
  -fno-sanitize-recover=all -Werror`, run by `tests/test_user_fault_policy.py`):
  the tail predicate accepts only `[base+code_bytes, base+4096)`; the stack predicate
  only the private stack page **and only with the CPU unable to set NX**; the fetch
  predicate only `0x14`/`0x15` with `RIP == CR2` (all 256 error values enumerated);
  the spanning-fetch predicate accepts only owned executable RIPs with `CR2` at the
  next page start at most 14 bytes ahead (and rejects 15+ bytes, backwards,
  same-page, non-adjacent, non-fetch and unowned RIPs); the vector-aware
  no-error-code proof
  accepts a **valid** and a poisoned user RSP, and rejects in-image RIPs, the stack
  page under NX, the supervisor half, one-past-page RIPs for fault-class vectors
  0/6/16, any other vector, and a one-past-page RIP more than one byte past. All
  also reject wrong frame/error-word offsets,
  wrong IST2 top, kernel CS/SS, mismatched or zero CR3, unaligned/oversized image, five
  live frames, an inactive or already terminated task, missing IF, IOPL/NT/VM and a null
  context. The existing strict/NX proofs are asserted to keep rejecting the same frames
  they rejected before.
- Regressions kept unchanged: `scripts/test_m5_user_fault_recovery.py` (E1),
  `scripts/test_m5_user_bad_ud_stack.py` (E3-E), `scripts/test_m5_user_bad_de_stack.py`
  (E3-F/Q, including its legacy `#MF`/`#DE` fail-stop and vector-16 UBSan matrix),
  `scripts/test_m5_user_x87_context.py` (E3-L), `scripts/test_m5_user_sse_context.py`
  (E3-O) and the existing E3-N NX assertions.
- Legacy boundary: the same code-tail program outside the guarded shell (M5-C1 build,
  `--user-app-source tail.S`) still fail-stops the whole kernel — real QEMU exit 45 and
  `M3_EXCEPTION V=0E` — so the new retirement is opt-in only.

## Limits

Only trusted compile-time ROMFS HKEX images in the opt-in shell, one active task, no
concurrency. The retirements do not map, unmap or retry anything and never dereference
the saved user RIP/RSP/CR2. The trap one-past-page allowance is limited to vectors 1 and
3 (`#DB`/`#BP`) and to the exact page boundary; fault-class `#DE`/`#UD`/`#MF` and every
error-code vector keep rejecting out-of-image and one-past-page RIPs. Page-spanning
instruction fetch is limited to error `0x14`/`0x15` with `CR2` at the first byte of the
immediately adjacent page and at most 14 bytes ahead of an owned executable RIP
(a 15-byte instruction including the refused byte). `#NM`, `#XM`
and `#AC` remain fail-stop: `#XM` was
investigated for this gate and **QEMU TCG never delivers it** (with `CR4.OSXMMEXCPT` set
and an unmasked `MXCSR`, an unmasked SIMD invalid operation still ran to the trailing
`UD2`), so no owned `#XM` retirement was added; today the loader keeps `OSXMMEXCPT` clear
and such an error is contained as `#UD`. XSAVE/AVX state, a non-executable guarantee on
CPUs without NX, arbitrary/external ELF authentication, SMP, UEFI, a calibrated timer,
weak memory ordering and physical hardware remain OPEN and are not claimed. A fault
outside the guarded shell still fail-stops the kernel by design.
[M5 tracking issue #75](https://github.com/Eun-si123/html-kernel-os/issues/75).
