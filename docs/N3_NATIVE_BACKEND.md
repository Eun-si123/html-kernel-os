# N3 — direct x86-64 machine code packaged as a Ring 3 HKEX user program

Status: **implemented for the `user` (Ring 3 HKEX) target**. `compiler/native_x86.py`
now emits, from the N0 typed IR and with no C compiler, assembler or linker in
the path, a complete one-page `HKEX` image that the existing kernel loader maps
at `0x400000000000` and executes at CPL3, speaking the kernel's `int 0x80`
register ABI. N4 (native kernel object + native BIOS boot) is delivered in
[N4_NATIVE_BACKEND.md](N4_NATIVE_BACKEND.md); N5 (browser backend) remains open.
The generated-C path (GCC/TinyCC) is unchanged and remains the differential
oracle for this target.

Tracking: [Issue #118](https://github.com/Eun-si123/html-kernel-os/issues/118).
Research and the decision record are in
[NATIVE_BACKEND.md](NATIVE_BACKEND.md); the Linux-target milestone is
[N2_NATIVE_BACKEND.md](N2_NATIVE_BACKEND.md).

> N3: Full subset and Ring3 HKEX: source/backend attestation, relocations,
> memory checks, bounded output, x2APIC timeout, reclaim; differential tests at
> width/sign/overflow/control flow/functions/arrays/faults.

## 1. What was delivered

| Path | Role |
| --- | --- |
| [../compiler/native_x86.py](../compiler/native_x86.py) | `build_hkex` / `compile_user_source` / `compile_user_program`, the `--target user` CLI, the Ring3 emission profile and the HKEX packager |
| [../tests/test_native_ring3.py](../tests/test_native_ring3.py) | 25 host tests: container, position independence, syscall ABI (byte level and disassembly), fault ABI, budgets, fail-closed, CLI, plus one opt-in real-CPL3 test when QEMU/gcc/xorriso exist |
| [../scripts/test_native_ring3.py](../scripts/test_native_ring3.py) | The real QEMU proof: native HKEX vs the C/HKEX backend for every corpus program, faults, provenance, denials |
| [../scripts/build_boot.py](../scripts/build_boot.py) | `--user-app-native-proof`: the HTML user ABI is granted to an image only when `compiler/native_x86.py --target user` regenerates it byte-exactly from the source |

```sh
# Direct machine code -> Ring3 HKEX, no C anywhere in the path:
python3 compiler/native_x86.py examples/user-programs/html-hello.html \
        --target user --out build/hello.hke
# -> Generated build/hello.hke (user Ring3 HKEX, 291 bytes, code 259 bytes,
#    fnv1a 15a99077, source sha256 ...)

# Real BIOS QEMU at CPL3, differential against the C/HKEX backend:
python3 scripts/test_native_ring3.py
python3 -m unittest tests.test_native_ring3 -v
```

## 2. The image contract, and how each part is met

The loader ([M5_USER_LOADER.md](M5_USER_LOADER.md)) copies the code into **one
private read-only 4 KiB page** at `HTMLK_M4_USER_BASE` (`0x400000000000`), gives
one writable 4 KiB stack page, enters at code offset zero, and then enforces the
syscall contract in `boot/user_probe.c` / `boot/user_text_policy.c`.

| Contract | How this backend meets it |
| --- | --- |
| `HKEX` header, 32 bytes, exact little-endian fields, `32 + code <= 4096` | `hkex_header()` builds the identical header; `tests/test_native_ring3.py` compares the whole image with `scripts/build_user_image.pack` and recomputes the FNV-1a independently |
| code length 1..4064, exact file match | refused with a diagnostic naming 4064 bytes when code + text data would not fit |
| relocation free, position independent | every literal is reached with `LEA rdi,[rip+disp32]`; an absolute data address is an encoder invariant failure, and a test asserts no `0x400000000000` value is baked in |
| entry at code offset zero | the program's prologue is the first emitted byte; no entry stub or linker is involved |
| syscall 0 probe `RDI=0x1234` first | emitted before any statement, after a real `PUSH`/`POP` store-read-back of the private stack |
| report syscall per `<print>`: `2` unsigned, `4` signed, `3` text (`RDI` pointer, `RSI` length) | one call per `PrintValueIR`/`PrintTextIR`; text pointers are RIP-relative into the same page |
| ≤ 8 reports, worst-case | the typed IR refuses a ninth potential report for the `user` target before any byte is emitted |
| text 1..96 bytes, printable ASCII + newline | the IR refuses it, and the emitter refuses again rather than relying on the kernel |
| exit `1` with the `<halt code>` (0..255) | emitted at the program's exit label with the checked code |
| fault = syscall `99` then `UD2` | zero-divisor and runtime array-bound guards call one abort body, exactly like the C path's `htmlk_user_abort` |
| one stack page | frames are summed and refused when they cannot fit 4096 bytes minus a 768-byte reserve for call and expression temporaries |
| no privileged instruction | no `OUT`, `CLI`, `HLT`, `SYSCALL`; a test asserts `0F 05` never appears |

## 3. Evidence obtained, and its class

| Claim | Evidence | Class |
| --- | --- | --- |
| The bytes are machine code emitted here, not C and not an interpreter | `compiler/native_x86.py` writes every byte; tests assert the image is a valid HKEX and contains no Linux `syscall` instruction | source + host tests |
| Actual CPL3 execution of the native image | `scripts/test_native_ring3.py`: 6 corpus programs booted in real BIOS QEMU (Limine ISO, `run /apps/hello.hke`) with `M5_C_ROMFS_PROGRAM_LOADED`, `M5_C_USER_PAGES_READY`, `M5_C_RING3_STACK_OK`, the reports, `M5_C_RING3_EXIT_OK` and 6-frame reclaim | real CPU, QEMU |
| Same semantics as the verified C/HKEX path | the same 6 programs built twice (native vs `scripts/build_html_user_image.py`) produce **identical** `M5_*` event sequences: `2026`; the text report; `tick`×2 + `2026`; six signed/unsigned i64/u64 reports; three array/function/while values; the u64 maximum twice with `<halt code="7"/>` → `M5_RUN_EXIT_CODE=7` | real CPU, differential |
| Faults are the ABI's, not silent values | dynamic zero divisor and dynamic out-of-range index each produce `M5_E_USER_BAD_SYSCALL` + `M5_E_BAD_SYSCALL_FRAMES_RECLAIMED`, twice per boot, with the earlier report still delivered and the shell re-runnable | real CPU, QEMU |
| Determinism and provenance | byte-identical rebuild; changed source (`- 1046` → `- 1047`) changes the HKEX and the CPU's UART value; `source_sha256` is the exact source digest | host tests + QEMU source mutation |
| No silent ABI widening | the same native bytes embedded with `--user-app-image` but **without** `--user-app-native-proof` keep the legacy single-report ABI: the text report is rejected as an unknown syscall and the task is reclaimed | real CPU, QEMU |
| Proof is byte-exact, not a flag | a tampered image fails `--user-app-native-proof` before any ISO exists; the proof recompiles a snapshot of the source with the selected backend | build-time denial |
| Budgets fail closed | >4064 code bytes, >4096 stack bytes, text >95 visible bytes or non-ASCII, `halt code` >255, and the kernel (N4) target are all refused with a diagnostic | host tests |

**Not obtained, and not claimed:** a native kernel object or ISO, a *native*
kernel boot (both delivered separately by N4 in
[N4_NATIVE_BACKEND.md](N4_NATIVE_BACKEND.md)), UEFI, SMP, a calibrated runtime
ratio against `gcc -O2`, an authenticity signature (FNV-1a detects corruption
only), or untrusted-code sandboxing. The kernel's own CPL3 mechanics (paging, TSS/IST, x2APIC timeout,
fault policy) are unchanged by this milestone and keep their own evidence.

Since the 2026-12-31 owner direction ([DECISIONS.md](DECISIONS.md)) the N3 backend has no report limit (`RING3_REPORT_LIMIT = None`) and lowers `<repeat>`/`<while>` with the same signed 32-bit counter range as Linux (only the ring0 kernel keeps 64 iterations); a Ring3 run is bounded by the kernel's mandatory x2APIC CPU-time limit ([M5_USER_TIMEOUT.md](M5_USER_TIMEOUT.md)). The browser `/live/` guest re-applies the bounded profile before lowering.

## 4. Measured artifacts (local, x86-64 Linux)

| Example | HKEX bytes | `.text` bytes | text data bytes | C/HKEX bytes |
| --- | --- | --- | --- | --- |
| `html-hello.html` | 291 | 259 | 0 | 112 |
| `html-i64-report.html` | 293 | 261 | 0 | 155 |
| `html-message.html` | 154 | 122 | 27 | 155 |
| `html-multireport.html` | 197 | 165 | 5 | 138 |
| `html-tcc-stress.html` | 483 | 451 | 0 | 130 |
| `html-u64-report.html` | 196 | 164 | 0 | 123 |

The largest corpus program uses **483 of the 4064 available code bytes (11.9 %)**;
the synthetic semantics differential below uses 948 (23.3 %). The N3 size gate
therefore has room for this language's whole statement/expression set. Compile
time is in-process Python and is not reported here as a runtime benchmark.

The semantics differential program (width wrap, `i32` overflow, `INT_MIN/-1`,
`INT_MIN%-1`, overshift, `while`+`break`/`continue` with an array, function +
`if` + comparison, and the required final report) must produce, on both
backends and on the real CPU: `0`, `-2147483648`, `-2147483648`, `0`, `0`, `26`,
`200`, `2026`.

## 5. Command reference

```sh
python3 compiler/native_x86.py examples/user-programs/html-message.html --target user --out build/message.hke
python3 -m unittest tests.test_native_ring3 -v          # host contracts (+ one CPL3 test if tools exist)
python3 scripts/test_native_ring3.py                    # real QEMU differential (needs QEMU, gcc, xorriso)
python3 compiler/native_x86.py examples/kernel.html --target kernel --out x.o   # N4 object instead
```

Building an ISO that runs a native image with the checked HTML ABI:

```sh
python3 scripts/build_boot.py --source examples/kernel.html --out build/native.iso \
  --exception-idt --tss-ist --romfs-run-console --user-fault-recover --user-timeout \
  --user-app-image build/message.hke \
  --user-app-html-proof examples/user-programs/html-message.html --user-app-native-proof
```

## 6. Limits

* Same language surface and the same deliberate scope as N2: no optimizer, no
  register allocation beyond stack slots, no constant folding; frame slots are
  8 bytes each even for `u32`.
* Numeric reports are not range-limited at compile time (a value is runtime
  data). Under a build without `HTMLK_M5_USER_U64_OUTPUT` the kernel only
  accepts `0..9999`; the standard `--user-app-html`/proof modes enable the full
  u64 and signed reports.
* Text reports are one printable-ASCII line each, at most 96 bytes, and only
  from the read-only code page — there is no user data page or arbitrary string
  construction, exactly as the kernel's text policy requires.
* The single stack page bounds program frames; a program that needs more is
  refused rather than given a second page.
* An infinite loop in a native image is still only retired by the kernel's
  x2APIC user timeout, which is a kernel property this milestone does not
  change.
* CI wiring: `tests/test_native_ring3.py` runs in the existing
  `python -m unittest discover -s tests` step. `scripts/test_native_ring3.py` is
  a normal QEMU script like the other `scripts/test_m5_*.py` proofs, but
  `.github/workflows/` is outside this change's scope, so no new workflow step
  invokes it; CI therefore carries the host contracts and the local/QEMU
  differential is reproduced by running the script.
