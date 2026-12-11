# N2 — direct x86-64 machine-code backend for the Linux target

Status: **the Linux (`linux`) half of the direct backend, as delivered by N2**.
The Ring3 `user`/HKEX half is [N3](N3_NATIVE_BACKEND.md) and the ring-0
`kernel` half is [N4](N4_NATIVE_BACKEND.md), both delivered later by the same
emitter; N5 stays open. This page describes the Linux
packager and its evidence, and its statements about Ring3 packaging are the N2
snapshot, superseded by the N3 page where they differ. The generated-C path
(GCC/TinyCC) is unchanged and remains the differential oracle.

Tracking: [Issue #118](https://github.com/Eun-si123/html-kernel-os/issues/118).
Research and the decision record remain in [NATIVE_BACKEND.md](NATIVE_BACKEND.md);
this page is the implementation and evidence ledger for the milestone N2 text:

> N2: experimental direct backend for small integer programs; run native Linux
> ELF without invoking any C compiler for source lowering. Verify machine code,
> ABI, changed-source output, negative inputs and reproducibility. Never fake
> native output with an interpreter.

## 1. What was delivered

| Path | Role |
| --- | --- |
| [../compiler/native_x86.py](../compiler/native_x86.py) | Encoder, IR→machine-code lowering, ELF64 packaging, CLI |
| [../tests/test_native_backend.py](../tests/test_native_backend.py) | 27 unit/execution tests (artifact shape, semantics, faults, determinism, disassembly, fail-closed boundaries) |
| [../scripts/test_native_linux.py](../scripts/test_native_linux.py) | Human-runnable proof: native vs unchanged C backend on every Linux example |

No existing compiler module was modified: the typed IR
([../compiler/ir.py](../compiler/ir.py)) is consumed unchanged, so the C backend
keeps its role as the semantic oracle instead of being refactored at the same
time.

```sh
# Direct machine code, no C compiler anywhere in the path:
python3 compiler/native_x86.py examples/math-kernel.html --out build/program
./build/program
# -> Arithmetic in HTML Kernel! / 14 / 16 / 18 / condition PASS / 18446744073709551615

# Differential + mutation + fault proof against the C backend:
python3 scripts/test_native_linux.py
```

API: `compile_source(source) -> NativeImage`, `compile_program(ProgramIR) ->
NativeImage`, `build(ProgramIR) -> NativeImage`; `NativeImage` exposes `elf`,
`entry`, `text`, `data`, `text_offset`, `attestation_offset`, `source_sha256`
and `write(path)`.

## 2. What the backend lowers

Every statement and expression node of the N0 typed IR, with the rules the IR
carries rather than re-derived at emission time:

| IR node | x86-64 lowering |
| --- | --- |
| `LiteralIR` | `MOV r64, imm32` (sign-extended) or `MOV r64, imm64` for wide unsigned literals |
| `VarIR`, `LetIR`, `SetIR` | 8-byte stack slot per `Binding`, `MOV [rbp+disp32], r64` |
| `ConvertIR` | canonical form only: `MOVSXD rax, eax` (signed 32), `MOV eax, eax` (unsigned 32), no-op widening, `MOV RAX, RDX`-free truncation by width |
| `UnaryIR` | `NEG`, `NOT`, identity, then 32-bit canonicalisation |
| `BinaryIR` `+ - *` | `ADD`/`SUB`/`IMUL` then truncation to the IR width (wrap is the hardware result, never C UB) |
| `BinaryIR` `/ %` | explicit zero test → fault path; signed `INT_MIN / -1` → `NEG` (wraps to `INT_MIN`), `INT_MIN % -1` → `0`; otherwise `CQO; IDIV` / `XOR edx,edx; DIV` |
| `BinaryIR` `<< >>` | `CMP count, width; JAE zero`, else `SHL`/`SHR` by `CL` |
| `BinaryIR` bitwise | `AND`/`OR`/`XOR` then truncation |
| `CompareIR` | `CMP` plus `SETcc`/`MOVZX`, signed vs unsigned condition chosen from `operand_type` |
| `BoolOpIR` | short-circuit branches, result materialised as `0`/`1` |
| `NotIR` | `XOR rax, 1` |
| `ArrayLoadIR`, `StoreIR` | `index*8` addressing off `rbp`; runtime bounds `CMP index, length; JB ok` → fault, static indices proven by the front end skip the check |
| `ArrayDeclIR` | `LEA rdi, [rbp+disp]; MOV ecx, length; XOR eax,eax; REP STOSQ` |
| `IfIR` | `TEST rax, rax; JZ` with an optional `else` block |
| `RepeatIR` (`<repeat>`, `<for>`) | hidden 8-byte counter slot, `CMP counter, count; JAE end`, index binding = `first + counter` |
| `WhileIR` | hidden counter slot ≤ `max`, test re-evaluated each iteration, `continue` → increment |
| `BreakIR`, `ContinueIR` | `JMP` to the loop's end / advance label |
| `ReturnIR` | value in `RAX`, `JMP` to the function epilogue (`LEAVE; RET`) |
| `CallIR` | arguments evaluated left-to-right into stack temps, then `RDI, RSI, RDX, RCX`; `CALL rel32` |
| `PrintTextIR` | `write(1, rodata, len)` through a retrying write helper |
| `PrintValueIR` | `print_u64` / `print_i64` helpers (decimal digits + newline) |
| `HaltIR` | `JMP` to the process exit (a halt *code* is Ring3-only and refused) |

Unsupported or unknown nodes raise `NativeBackendError`; they are never encoded
by guess. On this Linux packager the `kernel` and `user` targets are refused
before any byte is emitted, with a message naming `build_kernel_object` (the N4
kernel packager, [N4_NATIVE_BACKEND.md](N4_NATIVE_BACKEND.md)) and `build_hkex`
(the Ring3 packager, [N3_NATIVE_BACKEND.md](N3_NATIVE_BACKEND.md)).

### ABI and stack discipline

* System V AMD64 integer argument registers for ≤4 parameters (the language's
  limit), `RAX` for the return value. No vector, aggregate or stack arguments
  can occur, so those parts of the ABI are intentionally absent.
* One frame per entry/function: `PUSH RBP; MOV RBP, RSP; ADD RSP, -size`, where
  `size` covers every declared binding, every bounded loop counter and 8-byte
  alignment padding. Temporary operands use `PUSH`/`POP`, balanced at every
  join, so no value is live in a caller-saved register across a call.
* All values live in a **canonical 64-bit form** (unsigned 32-bit zero-extended,
  signed 32-bit sign-extended, `bool` as `0`/`1`), so 32-bit semantics are
  enforced by truncating at each producing operation. Scalar slots are 8 bytes
  and array elements 8 bytes even for `u32`; that is an internal choice, not an
  observable one.
* Callees here are emitted by this backend only. They use no SSE/`movaps`, so
  16-byte call-site stack alignment is not required; the image is therefore not
  a general-purpose System V library and is not linked against anything.

## 3. Artifact layout

| Property | Value |
| --- | --- |
| Format | ELF64 `ET_EXEC`, `EM_X86_64`, System V ABI, no interpreter |
| Load address | fixed `0x400000` (every address known at build time) |
| Segments | one `PT_LOAD`, `p_flags=R+X`, `p_offset=0` covering the whole file; one `PT_NOTE` pointing inside it |
| Sections / relocations | none: `e_shoff = 0`, `e_shnum = 0`, no `.rela*`, no `.dynamic`, no `DT_NEEDED` |
| Attestation | `PT_NOTE` (`name="HTMLK"`) carrying `backend=…`, `target=linux`, `source-sha256=<exact source digest>` |
| I/O | `write` (fd 1 stdout, fd 2 for fault markers) and `exit_group`; nothing else |
| Exit status | `0` on normal completion; `65` zero-divisor; `66` array bounds — the same statuses and stderr markers the C backend's Linux path uses |
| Determinism | layout, helper order, data-blob order and instruction choice depend only on the program; two builds are byte-identical |
| Size | 516–1752 bytes for the checked example corpus (see §5) |

Runtime helpers (`write` retry, `print_u64`, `print_i64`, the two fault stubs)
are appended only when used, so a program that never divides carries no
division-fault code.

## 4. Evidence obtained, and its class

| Claim | Evidence | Class |
| --- | --- | --- |
| Machine code, not C, not an interpreter | `compiler/native_x86.py` emits all bytes; tests assert the image contains none of the C backend's artefacts and execute the ELF process directly | source + local execution |
| Same observable behaviour as the verified path | `scripts/test_native_linux.py`: 23 Linux examples, native stdout == `gcc -O2` C-backend stdout and same exit status | local differential execution |
| Recorded native outputs reproduced | `tests/test_native_backend.py::test_corpus_matches_recorded_native_stdout` against the outputs recorded by the repo's Linux/QEMU acceptance scripts (16 programs) | local execution against recorded evidence |
| Semantics outside C defined behaviour | 29 semantic cases: 32/64-bit wrap, `INT_MIN/-1`, `INT_MIN%-1`, truncating division, unsigned division, overshift, signed/unsigned compare, short-circuit, conversions, loops, arrays, scoping, functions | local execution |
| Fault paths | zero divisor → stderr `HTMLK_DIVIDE_BY_ZERO`, exit 65; dynamic out-of-range index/store → `HTMLK_ARRAY_BOUNDS`, exit 66; literal faults rejected by the front end | local execution |
| Encoder correctness | `objdump -D -b binary -m i386:x86-64` decodes every byte of `.text` with no `(bad)` and full coverage; hand-checked instruction byte tables | independent disassembler |
| Reproducibility | byte-identical rebuild, identical bytes from another working directory, changed source → changed bytes and changed output | local execution |
| Fail closed | the `kernel` target, a `user` program handed to this Linux packager, Ring3 halt codes and unknown IR nodes are refused with a diagnostic (the Ring3 target itself is N3) | unit tests |
| CI | PR [#163](https://github.com/Eun-si123/html-kernel-os/pull/163): `Validate prototype` (including the `objdump` round-trip and the `gcc` differential test), CodeQL, Gitleaks and Agent standards integrity checks | CI |

**Not obtained by N2, and not claimed by this page:** kernel object, Limine
ISO, BIOS/UEFI boot, CPL3/Ring3 HKEX execution, x2APIC timeout or reclaim,
physical hardware, browser execution, and any performance ratio against
`gcc -O2`. (CPL3 HKEX execution was obtained later by N3, under its own
evidence ledger in [N3_NATIVE_BACKEND.md](N3_NATIVE_BACKEND.md).)

## 5. Measured artifacts (local, `x86-64` Linux)

| Example | ELF bytes | `.text` bytes | rodata bytes |
| --- | --- | --- | --- |
| `kernel.html` | 516 | 123 | 52 |
| `human-agent-hello.html` | 544 | 204 | 0 |
| `framebuffer-kernel.html` | 696 | 281 | 72 |
| `math-kernel.html` | 794 | 413 | 42 |
| `array-kernel.html` | 1124 | 731 | 52 |
| `signed-bits-kernel.html` | 1752 | 1320 | 96 |
| `m2-exercises-kernel.html` | 1558 | 1162 | 54 |

Compilation is in-process Python: ~1.8 ms per program for the largest example
(`signed-bits-kernel.html`, 1699 source bytes) on the development host. That is
a compile-time measurement of this backend only; it is **not** a runtime
benchmark and says nothing about generated-code speed, which remains unmeasured
(see [PERFORMANCE.md](PERFORMANCE.md)).

## 6. Limits and known deviations

* **No optimizer.** No register allocation beyond stack slots, no constant
  folding, no scheduling. Runtime speed must not be claimed before matched
  benchmarks exist.
* **I/O error reporting differs.** The C path's `main` returns non-zero when
  `fflush`/`ferror` reports a failed stdout write. The native path retries short
  writes but exits `0` even if a write ultimately failed (it only stops
  looping). A program's exit status therefore cannot currently be used to
  detect a closed stdout.
* **Fixed load address, single RX segment.** Fine for a one-shot process; it is
  not PIE, has no writable data segment (all mutable state is on the stack) and
  no `NX`-relevant segmentation of its own.
* **Frame size.** Array elements occupy 8 bytes each even for `u32`, so frames
  are larger than the C compiler's; the language's arrays are ≤64 elements.
* **No signal/exception recovery.** A CPU fault that is not one of the
  language's two defined faults (which are explicit branches, not hardware
  traps) terminates the process by signal. Checked programs cannot reach one.
* **Target surface.** Only `linux`. There is no object-file, Limine, HKEX or
  browser emitter here, so nothing in this page transfers to those claims.

## 7. What N3/N4/N5 still need

* **N3 (Ring3 HKEX) — delivered**, see [N3_NATIVE_BACKEND.md](N3_NATIVE_BACKEND.md):
  a flat one-page image with no relocations and entry at page start, the
  `int 0x80` register ABI (probe, report id/arg, text pointer/length, exit,
  abort), byte-identical `--user-app-native-proof`, the 8-report/95-byte text
  budgets, and real QEMU CPL3 evidence with the x2APIC user timeout and frame
  reclaim. The size gate N2 left open now has a measured answer: the largest
  user corpus program needs 483 of 4064 code bytes.
* **N4 (kernel object + real boot) — delivered**, see
  [N4_NATIVE_BACKEND.md](N4_NATIVE_BACKEND.md): an ELF64 relocatable object with
  `.text/.rodata` and `R_X86_64_PC32` relocations onto its own literal pool, the
  global `kernel_main(void)` entry, the C kernel's COM1/debugcon port I/O and
  fault markers, then a Limine ISO and actual BIOS QEMU boot that must match the
  C kernel's trace and status, source mutation included.
* **N5 (browser/pure-Python path).** The backend is already polynomial-time
  pure Python with no toolchain dependency, which is the property
  [NATIVE_BACKEND.md](NATIVE_BACKEND.md) §2.5 wanted for the Pyodide worker; the
  in-browser WASM x86 guest path is still [Issue #112](https://github.com/Eun-si123/html-kernel-os/issues/112).
* Open owner questions from [NATIVE_BACKEND.md](NATIVE_BACKEND.md) §9 remain
  open (Rust acceptance, second ISA, browser as product requirement, acceptable
  runtime ratio, and whether the differential suite runs on every PR — it does
  today, and costs about 9 s including 23 `gcc` builds).

## 8. Command reference

```sh
python3 compiler/native_x86.py examples/kernel.html --out build/native-kernel
python3 compiler/native_x86.py examples/user-programs/html-hello.html --target user --out x.hke   # N3 Ring3 HKEX
python3 compiler/native_x86.py examples/kernel.html --target kernel --out x.o                     # N4 relocatable kernel object
python3 -m unittest tests.test_native_backend -v
python3 scripts/test_native_linux.py                                        # needs gcc
```
