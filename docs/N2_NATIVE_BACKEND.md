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

## Reading map

**Core (what N2 is):** [§1 What was delivered](#1-what-was-delivered) · [§2 What the backend lowers](#2-what-the-backend-lowers) · [§3 Artifact layout](#3-artifact-layout) · [§4 Evidence obtained, and its class](#4-evidence-obtained-and-its-class) · [§5 Measured artifacts](#5-measured-artifacts-local-x86-64-linux) · [§6 Limits and known deviations](#6-limits-and-known-deviations) · [§7 What N3/N4/N5 still need](#7-what-n3n4n5-still-need) · [§8 Command reference](#8-command-reference)

**Optimization ledger:** [§9 N2.5](#9-n25--register-resident-top-level-scalar-locals) · [§10 N2.6](#10-n26--operand-placement-and-fused-compare-and-branch) · [§11 N2.7](#11-n27--statically-indexed-array-elements-in-registers-and-adjacent-store-to-load-forwarding) · [§12 N2.8](#12-n28--constant-folding-and-strength-reduction-of-constant-operands) · [§13 N2.9](#13-n29--register-direct-operands-register-loop-counters-and-a-wide-literal-pool) · [§14 N2.10](#14-n210--array-indexes-the-ir-proves-in-range-carry-no-runtime-bounds-check) · [§15 N2.11](#15-n211--no-frame-for-a-register-only-leaf-and-a-branchless-single-assignment-if) · [§16 N2.12](#16-n212--caller-saved-homes-for-a-call-free-function-and-destination-directed-lea) ·
[§17 N2.13](#17-n213--a-branchless-boolean-tree-and-shift-and-xor-into-the-destination) · [§18 N2.14](#18-n214--compact-immediates-and-rel8-branches-2026-12-15) · [§19 N2.15](#19-n215--frame-layout-by-size-class-2026-12-17) · [§20 N2.16](#20-n216--frame-blocks-ordered-by-weighted-access-density-2026-12-17) · [§21 N2.17](#21-n217--block-loop-counter-homes-rotated-unbounded-while-and-byte-rmw-pr-325-merged-2026-12-22) · [§22 N2.18](#22-n218--a-leaf-let-loads-straight-into-its-home-2026-12-24) · [§23 N2.19](#23-n219--leaf-values-go-straight-to-their-destination-and-dead-copies-fold-2026-12-25) · [§24 N2.20](#24-n220--a-64-bit-slot-leaf-compares-against-an-immediate-in-place-2026-12-25) ·
[§25 N2.21](#25-n221--a-zero-literal-loads-into-rax-with-the-three-byte-xor-idiom-2026-12-25) · [§26 N2.22](#26-n222--a-self-xorshift-v--v--v--k-is-folded-in-vs-own-home-2026-12-25) · [§27 N2.23](#27-n223--a-slot-leaf-operand-is-named-by-the-instruction-2026-12-25) · [§28 N2.24](#28-n224--a-literal-slot-write-is-one-immediate-store-2026-12-26) · [§29 N2.25](#29-n225--zero-a-register-with-the-32-bit-xor-idiom-2026-12-26) · [§30 N2.26](#30-n226--zero-registers-and-the-accumulator-with-the-2-byte-32-bit-xor-2026-12-26) · [§31 N2.27](#31-n227--a-jmp-to-the-very-next-byte-is-not-emitted-2026-12-26) · [§32 N2.28](#32-n228--a-forwarded-leaf-operand-operates-on-itself-in-rax-2026-12-26) ·
[§33 N2.29](#33-n229--addsub-by-one-use-the-one-byte-shorter-incdec-form-2026-12-26) · [§34 N2.30](#34-n230--a-shift-by-one-uses-the-two-byte-d1-form-2026-12-26) · [§35 N2.31](#35-n231--a-for-index-stored-before-the-body-is-not-reloaded-2026-12-26) · [§36 N2.32](#36-n232--a-u32-xor-or-and-or-right-shift-skips-the-trailing-mov-eaxeax-2026-12-28) · [§37 N2.33](#37-n233--an-inlined-calls-result-is-computed-straight-into-its-destination-home-2026-12-28) · [§38 N2.34](#38-n234--a-slot-homed-scalar-updates-in-place-through-a-memory-destination-2026-12-28) · [§39 N2.35](#39-n235--three-more-u32-results-skip-the-trailing-mov-eaxeax-2026-12-28) · [§40 N2.36](#40-n236--a-slot-homed-array-element-updates-in-place-2026-12-28) ·
[§41 N2.37](#41-n237--a-slot-homed-local-stores-a-leaf-register-directly-2026-12-28) · [§42 N2.38](#42-n238--a-computed-index-array-element-updates-in-place-2026-12-28) · [§43 N2.39](#43-n239--a-zero-store-reuses-an-rax-that-is-already-zero-2026-12-28) · [§44 N2.40](#44-n240--a-zero-store-after-the-array-zeroing-reuses-its-zero-rax-2026-12-28) · [§45 N2.41](#45-n241--a-nested-commutative-operand-spills-the-left-to-a-scratch-register-2026-12-28) · [§46 N2.42](#46-n242--a-zero-start-for-index-is-its-loop-counter-register-2026-12-28) · [§47 N2.43](#47-n243--the-linux-runtime-helpers-drop-a-dead-frame-and-redundant-moves-2026-12-28) · [§48 N2.44](#48-n244--the-linux-helpers-swap-their-arguments-with-xchg-and-keep-the-span-in-rbp-2026-12-28) ·
[§49 N2.45](#49-n245--the-range-proof-sees-guard-clauses-loop-invariants-and-shift-counts-2026-12-29) · [§50 N2.46](#50-n246--the-range-proof-bounds-loop-counters-iterations-and-guarded-cases-2026-12-29) · [§51 N2.47](#51-n247--array-contents-and-relational-bounds-join-the-range-proof-literal-arrays-skip-the-zero-fill-2026-12-29) · [§52 N2.48](#52-n248--a-register-homed-addsub-folds-into-lea-and-an-array-store-keeps-its-index-in-rcx-2026-12-29) · [§53 N2.49](#53-n249--a-literal-array-is-one-data-blob-copy-and-the-linux-helpers-shrink-their-encodings-2026-12-29) · [§54 N2.50](#54-n250--a-call-free-parameter-stays-in-its-abi-register-and-a-proven-loop-drops-its-max-counter-2026-12-29) · [§55 N2.51](#55-n251--a-loops-own-test-bounds-its-max-counter-2026-12-29) · [§56 N2.52](#56-n252--a-read-only-literal-array-stays-in-data-2026-12-30) ·
[§57 N2.53](#57-n253--four-small-codegen-trims-2026-12-30) · [§58 N2.54](#58-n254--the-last-max-loops-are-proven-from-their-own-bounds-2026-12-30) · [§59 N2.55](#59-n255--a-data-word-reciprocal-one-test-masks-direct-guard-branches-and-slot-index-folds-2026-12-30) · [§60 N2.56](#60-n256--bottom-tested-write-loop-rotated-indexed-for-and-a-codegen-size-combination-2026-12-30) · [§61 N2.57](#61-n257--consecutive-literal-equality-chains-as-a-range-test-a-32-bit-buffered-count-and-loop-if-constant-folding-2026-12-30) · [§62 N2.58](#62-n258--bare-constant-bounds-fold-into-loop-tests-provably-entered-count-up-while-loops-test-at-the-bottom-and-one-lea-buffer-addressing-2026-12-30) · [§63 N2.59](#63-n259--direct-bytes-addressing-nested-repeat-rotation-in-place-set-and-tiny-loop-unroll-2026-12-30) · [§64 N2.60](#64-n260--baseline-sse2-16-byte-byte-sum-reduction-for-counted-bytes-loops-2026-12-30) · [§65 N2.61](#65-n261--inline-pure-let-temporary-helpers-and-drop-unreachable-inlined-functions-2026-12-30) · [§66 N2.62](#66-n262--home-loop-body-and-branch-body-scalar-lets-in-leftover-registers-2026-12-30) · [§67 N2.63](#67-n263--name-movabs-only-literals-through-data-words-in-entry-and-helpers-2026-12-31) · [§68 N2.64](#68-n264--compact-small-immediate-moves-and-print-digit-step-2026-12-31) · [§69 N2.65](#69-n265--byte-width-test-pushpop-slot-stores-digit-xchg-and-shared-input-failure-tails-2026-12-31) · [§70 N2.67](#70-n267--loop-head-test-bounds-in-place-bss-count-add-and-loop-counter-incdec-2026-12-31) · [§71 N2.68](#71-n268--enter-frame-prologues-32-bit-helper-encodings-an-out_bytes-tail-jump-and-merged-literal-prints-2026-12-31) · [§72 N2.69](#72-n269--a-zero-based-for-index-shares-the-counter-slot-print-helpers-swap-with-xchg-and-tail-jump-2026-12-31) · [§73 Revert #502](#73-revert--the-enter-frame-prologue-is-three-instructions-again-2026-12-31) · [§74 N2.70](#74-n270--hot-path-codegen-trims-and-the-500-for-index-alias-fix-2026-12-31) · [§75 N2.71](#75-n271--register-resident-table-word-scanner-for-read-modeword-2026-12-31) · [§76 N2.72](#76-n272--one-index-memory-operand-read-modify-write-for-static-bss-word-arrays-2026-12-31) · [§77 Correctness fix #518](#77-correctness-fix--slot-homed-in-place-update-excludes-the-destinations-own-slot-pr-518-2026-12-31) · [§78 Correctness fix #521](#78-correctness-fix--nested-array-load-index-keeps-its-own-bounds-check-pr-521-2026-12-31) · [§79 N2.73](#79-n273--drop-the-redundant-shift-count-mask-on-bounded-u64-shifts-2026-12-31) · [§80 N2.74](#80-n274--branchless-bit-tested-counteraccumulator-increments-2026-12-31) · [§81 Correctness fix #532](#81-correctness-fix--keep-a-select-conditions-reads-live-in-dead-store-elimination-pr-532-2027-01-01) · [§82 N2.75](#82-n275--absolute-addressed-static-bss-word-indexing-and-shift-base-trim-2027-01-01) · [§83 N2.76](#83-n276--share-loop-counter-registers-with-disjoint-nested-lets-2027-01-02) · [§84 N2.77](#84-n277--prune-range-decided-unsigned-branches-2027-01-02) · [§85 N2.78](#85-n278--destination-form-nested-leaf-chains-and-indexed-frame-word-read-modify-write-2027-01-02) · [§86 N2.79](#86-n279--loop-versioned-array-bounds-guards-for-bounded-leaf-loops-2027-01-02) · [§87 N2.80](#87-n280--read_word-fast-path-scanner-for-linux-word-reads-2027-01-02) · [§88 N2.81](#88-n281--non-zero-for-index-counter-aliasing-and-in-place-magic-mod-zero-compare-2027-01-02) · [§89 N2.82](#89-n282--read_line-fast-path-scanner-for-linux-line-reads-2027-01-02) · [§90 N2.83](#90-n283--home-a-proven-safe-bounded-shift-counter-in-rcx-2027-01-02) · [§91 Correctness fix #641](#91-correctness-fix--halving-search-max-cap-for-divisors-above-two-pr-641-2027-01-03) · [§92 N2.84](#92-n284--bulk-rep-movsb-fast-path-for-linux-read-modebytes-reads-pr-638-2027-01-03)

Current status and limits are summarized in [STATUS.md](STATUS.md); measured
comparisons are in [PERFORMANCE.md](PERFORMANCE.md); the Ring3 and kernel
packaging halves are [N3_NATIVE_BACKEND.md](N3_NATIVE_BACKEND.md) and
[N4_NATIVE_BACKEND.md](N4_NATIVE_BACKEND.md).

## 1. What was delivered

| Path | Role |
| --- | --- |
| [../compiler/native_x86.py](../compiler/native_x86.py) | Encoder, IR→machine-code lowering, ELF64 packaging, CLI |
| [../tests/test_native_backend.py](../tests/test_native_backend.py) | 87 unit/execution tests (artifact shape, semantics, faults, determinism, disassembly, fail-closed boundaries, and the §9–§12 optimization ledgers) |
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
| `LiteralIR` | `MOV r64, imm32` (sign-extended) or `MOV r64, imm64` for wide unsigned literals; a constant subtree reaches here as one move (§12) |
| `VarIR`, `LetIR`, `SetIR` | 8-byte stack slot per `Binding`, `MOV [rbp+disp32], r64`; a qualifying top-level scalar keeps its value in a callee-saved register instead (§9) |
| `ConvertIR` | canonical form only: `MOVSXD rax, eax` (signed 32), `MOV eax, eax` (unsigned 32), no-op widening, `MOV RAX, RDX`-free truncation by width |
| `UnaryIR` | `NEG`, `NOT`, identity, then 32-bit canonicalisation |
| `BinaryIR` `+ - *` | `ADD`/`SUB`/`IMUL` then truncation to the IR width (wrap is the hardware result, never C UB); for the commutative operators a non-faulting single-load operand may be lowered after the nested one instead of being spilled (§10), and a constant operand is applied as the immediate or strength-reduced to a shift or one `LEA` (§12) |
| `BinaryIR` `/ %` | explicit zero test → fault path; signed `INT_MIN / -1` → `NEG` (wraps to `INT_MIN`), `INT_MIN % -1` → `0`; a power-of-two divisor becomes a shift, a mask, or the signed bias sequence, so no `IDIV` and no divisor test is emitted for it (§12); otherwise `CQO; IDIV` / `XOR edx,edx; DIV` |
| `BinaryIR` `<< >>` | `CMP count, width; JAE zero`, else `SHL`/`SHR` by `CL` |
| `BinaryIR` bitwise | `AND`/`OR`/`XOR` then truncation |
| `CompareIR` | `CMP` plus `SETcc`/`MOVZX`, signed vs unsigned condition chosen from `operand_type`; as an `if`/`while` test it becomes the exit branch directly, without materialising `0`/`1` (§10) |
| `BoolOpIR` | short-circuit branches, result materialised as `0`/`1` |
| `NotIR` | `XOR rax, 1` |
| `ArrayLoadIR`, `StoreIR` | `index*8` addressing off `rbp`; runtime bounds `CMP index, length; JB ok` → fault, skipped when the front end proves a literal index or when this backend proves the index is in range from the program's own loop and branch facts (§14); a statically indexed element that a register home holds (§11) is a register move in either direction |
| `ArrayDeclIR` | `LEA rdi, [rbp+disp]; MOV ecx, length; XOR eax,eax; REP STOSQ` |
| `IfIR` | `TEST RAX, RAX; JZ` with an optional `else` block, or a fused comparison branch (§10) |
| `RepeatIR` (`<repeat>`, `<for>`) | hidden 8-byte counter slot, `CMP counter, count; JAE end`, index binding = `first + counter` |
| `WhileIR` | hidden counter slot ≤ `max`, test re-evaluated each iteration, `continue` → increment |
| `BreakIR`, `ContinueIR` | `JMP` to the loop's end / advance label |
| `ReturnIR` | value in `RAX`, `JMP` to the function epilogue (`LEAVE; RET`); a bare `<return/>` in a `returns="void"` function (`value` absent) jumps to the epilogue without touching `RAX` |
| `CallIR`, `CallStmtIR` | arguments evaluated left-to-right into stack temps, then `RDI, RSI, RDX, RCX`, plus `R8, R9` for the fifth and sixth Linux parameters; `CALL rel32`. `CallStmtIR` is a `<call value="fn(...)"/>` statement whose result is discarded (PR #314) |
| `PrintTextIR` | buffered `out_bytes` on stdout; `stream="stderr"` flushes stdout then `write(2, rodata, len)` |
| `PrintValueIR` | `print_u64` / `print_i64` helpers (decimal digits + newline); `stream="stderr"` flushes stdout then `eprint_u64` / `eprint_i64` (`write_fd` fd 2) |
| `InputIR` | integer token from buffered stdin (`input_stdin`) or `argv[k]` (`input_arg`); failures write `HTMLK_INPUT_ERROR: EOF\|MISSING_ARG\|INVALID_TOKEN\|OUT_OF_RANGE` to stderr and exit 67 |
| `ReadIR` | stdin `mode="line"`/`"word"` (`read_line`/`read_word`) into a `bytes` buffer, or `arg="k"` (`read_arg`, entry stack pointer in `R15`) copying `argv[k]`; missing argument or overflow writes the matching `HTMLK_INPUT_ERROR` to stderr and exits 67 (PR #319) |
| `HaltIR` | `JMP` to the process exit; on Linux the final `<halt code="N"/>` flushes buffered stdout and exits with N (1 on a stdout write failure), while the kernel target refuses a halt code |

Unsupported or unknown nodes raise `NativeBackendError`; they are never encoded
by guess. On this Linux packager the `kernel` and `user` targets are refused
before any byte is emitted, with a message naming `build_kernel_object` (the N4
kernel packager, [N4_NATIVE_BACKEND.md](N4_NATIVE_BACKEND.md)) and `build_hkex`
(the Ring3 packager, [N3_NATIVE_BACKEND.md](N3_NATIVE_BACKEND.md)).

### ABI and stack discipline

* System V AMD64 integer argument registers for up to 4 parameters on
  kernel/Ring3 and up to 6 (`RDI, RSI, RDX, RCX, R8, R9`) on Linux, `RAX` for
  the return value. No vector, aggregate or stack arguments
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
| I/O | `write` (fd 1 stdout, fd 2 stderr and fault markers), `read` (stdin), `exit_group`; nothing else |
| Exit status | `0` on normal completion; `65` zero-divisor; `66` array bounds; `67` input error (`HTMLK_INPUT_ERROR`); `68` recursion overflow (`HTMLK_STACK_OVERFLOW`); a final Linux `<halt code="N"/>` sets N; `1` on a stdout write failure — the same statuses and stderr markers the C backend's Linux path uses |
| Determinism | layout, helper order, data-blob order and instruction choice depend only on the program; two builds are byte-identical |
| Size | 516–1752 bytes for the checked example corpus (see §5) |

Runtime helpers (`write` retry, `print_u64`, `print_i64`, `eprint_u64`,
`eprint_i64`, `flush_stdout`, `input_stdin`, `input_arg`, `read_line`,
`read_word`, `read_arg` and the fault stubs) are appended only when used, so a
program that never divides carries no division-fault code and a program that
does not read arguments carries no `argv` code.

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
| Fail closed | the `kernel` target, a `user` program handed to this Linux packager, kernel halt codes, `stream="stderr"` on non-Linux targets and unknown IR nodes are refused with a diagnostic (the Ring3 target itself is N3) | unit tests |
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

* **Small fixed-home register allocation, no expression-level allocator.** Only
  the entry block's and a function's own top-level scalar bindings can live in
  `R12`–`R15` (§9), and only the statically indexed elements of a qualifying
  array can live in `R12`–`R15`/`RBX` (§11). Everything else — array elements
  with a computed index, nested declarations, loop indices, loop counters and
  expression temporaries — still round-trips through stack slots, so there is
  no general register allocation, no live-range analysis, no spilling
  policy and no scheduling. Operand placement is decided per instruction (§10),
  which removes the spill pair around a commutative operation and the boolean a
  comparison test used to materialise, adjacent store-to-load forwarding (§11)
  removes a reload that follows its own store, and a constant operand is folded
  or strength-reduced (§12) — but nothing is reordered or hoisted, and a value
  that is merely *loop-invariant* is still recomputed every iteration. Runtime
  speed is claimed only where §9–§12 measure it, workload by workload.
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

## 9. N2.5 — register-resident top-level scalar locals

Linux only, delivered on top of N2.4 ([#185](https://github.com/Eun-si123/html-kernel-os/pull/185),
merge `85a4722`). No IR, ABI, budget, workflow, site or LSP change. The Ring3
and kernel emitters are not touched: their artifacts identify as N3.0/N4.0 and
stay byte-identical (§9.3).

### 9.1 Rule

The rule is a fixed home per binding with no live-range analysis, so it cannot
reason about interference and therefore never lets two bindings share a home.

* **Candidate:** a *scalar* binding declared at the outermost block of the Linux
  entry program or of a function — a parameter or a top-level `<let>`. Arrays,
  nested `<let>` declarations, loop-index bindings and loop counters are never
  candidates.
* **Profit:** statically expanded reads ≥ 2, weighting each reference by the
  statement's loop multiplier (`StmtIR.weight`, the same weight the canonical
  work budget uses). A single read does not repay a save/restore pair.
* **Home:** the first four qualifying candidates in source order become `R12`,
  `R13`, `R14`, `R15`. Every other binding keeps its 8-byte stack slot, and the
  frame is otherwise laid out exactly as before; a register-resident binding's
  own slot is not allocated at all. When a Linux program has a recursive
  function, `R14` is reserved as the shared recursion-depth counter and is
  skipped by this home allocation (PR #313).

### 9.2 Call safety and fail-closed behaviour

`R12`–`R15` are callee-saved under System V AMD64, and every runtime helper and
inlined body this backend emits uses only `RAX`/`RCX`/`RDX`/`RSI`/`RDI` and
`R8`–`R11`, so a value kept there survives any call without extra spilling. An
emitted function pushes the homes it uses *before* `PUSH RBP` (so this frame's
slots keep their offsets) and pops them in reverse after `LEAVE`; `RSP` is
balanced on every return path. The process entry never returns to a caller, so
its own homes are not saved. `_Frame.store()` writes `RAX` to a binding's home
and `VarIR` reads from it; `_Frame.slot()` raises for a register-resident
binding, so a missed memory access fails closed in tests instead of reading a
stale slot. Evaluation order, fault order, width normalisation and the
zero-divisor/array-bounds paths are unchanged.

### 9.3 Evidence

**Instruction mix** of the extracted `mix` function of the
[compute fixtures](../benchmarks/compute/README.md), Linux emitter, before →
after. "Memory operands" counts instructions that read or write a frame slot.

| Workload | `.text` bytes | instructions | memory operands |
| --- | ---: | ---: | ---: |
| `mix` | 184 → 177 | 46 → 48 | 16 → 5 |
| `branch` | 144 → 141 | 33 → 35 | 12 → 5 |
| `array` | 191 → 192 | 49 → 51 | 22 → 19 |
| `calls` (`mix` + `step`) | 178 → 177 | 45 → 47 | 14 → 9 |

A register move (3 bytes) replaces a 4-byte load or store, so `.text` shrinks
while the instruction count rises slightly: the point of the change is fewer
memory round-trips, not fewer instructions.

**Timing** (TSC ticks per call, 50,000 calls, invariant TSC, CPU 2 affinity,
ABBA, 3 repeats per placement and 16 code placements 4 bytes apart, median over
placements). The placement sweep is not decoration: the *same* code moved by 8
bytes in an earlier pilot varied by 9.2%, which is wider than this change.

| Workload | N2.4 | N2.5 | ratio | placements faster |
| --- | ---: | ---: | ---: | ---: |
| `mix` | 625.9 | 628.1 | 1.006 | 4/16 |
| `branch` | 585.8 | 555.2 | 0.949 | 15/16 |
| `array` | 371.6 | 369.6 | 0.996 | 12/16 |
| `calls` | 298.9 | 296.1 | 0.996 | 10/16 |

Only the branch-heavy workload improves consistently (5.1%, 15/16 placements);
`mix`, `array` and `calls` are unchanged inside the placement noise (±1%, 4–12
wins out of 16). That is the honest result: on a loop whose carried value feeds
a data-dependent branch, keeping it out of the slot removes a store-forwarding
hop from the branch's dependency chain, while in the other workloads the multiply
chain and the remaining slot accesses hide the difference.

**No GCC column on this host.** The measurement host has no C toolchain, so the
repository harness (`scripts/benchmark_compute.py`, which needs `gcc` and
`objcopy` for its driver) could not be run; the direct side was timed with a
hand-assembled driver that calls the byte-exact extracted function and checks an
independent Python oracle checksum on every run. The GCC differential suite runs
in CI. Reproduce the comparison on an allowed GCC host with isolated checkouts of
the two revisions:

```sh
for workload in mix branch array calls; do
  taskset -c 2 python3 scripts/benchmark_compute.py --workload "$workload" --htmlk-only \
    --calls 50000 --trials 9 --out "/tmp/$workload.json"
done
```

**Artifacts.** All 32 accepted Linux example images rebuild: `.text` 19,393 →
19,066 bytes (−1.69%), ELF bytes −328 in total, 25 images changed and 7
byte-identical, and no image grew. All 23 accepted Ring3 HKEX images are
byte-identical, and the kernel object of `examples/kernel.html` is byte-identical
(`test_ring3_and_kernel_artifacts_ignore_this_optimization` proves this by
disabling the selection and comparing artifacts).

**Regression tests** (`tests/test_native_backend.py`, section "Register-resident
top-level scalar locals (N2.5)"): selection order and the four-register cap, the
fifth binding staying in memory, arrays/nested declarations/single reads staying
in slots, determinism and the default-off frame, the exact prologue/epilogue
push/pop bytes, the entry's lack of save/restore, Ring3/kernel immunity, a 64-step
multiply/add accumulator against a Python oracle, an entry home surviving a call
whose own function uses homes, `while` with `i32` wrap semantics, shadowed and
fifth bindings, and both runtime faults (exit 65 / 66 with their stderr markers).

### 9.4 Not claimed

This is not a register allocator: nested declarations, loop indices, loop
counters and expression temporaries still use slots, and there is no spilling
policy, no live-range analysis and no profitability model beyond the read count.
The measured gap to GCC is not closed by this slice, and no whole-program,
kernel, Ring3, QEMU or physical-hardware performance claim is made here.

## 10. N2.6 — operand placement and fused compare-and-branch

Linux only, delivered on top of N2.5 ([#189](https://github.com/Eun-si123/html-kernel-os/pull/189),
merge `4501e0b`). No IR, ABI, budget, workflow, site or LSP change. The Ring3
and kernel emitters are not touched: their artifacts identify as N3.0/N4.0 and
stay byte-identical (§10.3).

### 10.1 Rule

Two independent decisions, both taken per instruction from the IR shape alone
and both valid only where the operands make them unobservable.

* **Commutative leaf-first.** For `+`, `*`, `&`, `|` and `^`, if one operand is
  a *single load* — a literal, a resolved scalar local, or an array element
  with a statically proven literal index (the same `_is_leaf` predicate) — and
  the other is a nested expression, the nested side is lowered first and the
  leaf is loaded straight into `RCX` afterwards. A single load cannot fault,
  cannot call and touches no other register, so lowering it second cannot
  reorder a fault or an observable effect, and the result of a commutative
  operation does not depend on which side was produced first. This removes the
  `PUSH RAX` / `MOV RCX, RAX` / `POP RAX` round trip that used to keep a left
  value alive across the right side's evaluation. Every non-commutative
  operator (`-`, `/`, `%`, shifts) and both comparisons keep source order
  unconditionally.
* **Comparison into its branch.** An `IfIR` or `WhileIR` test that is a
  `CompareIR` is emitted as its `CMP` plus the *inverse* condition branch to
  the block's exit label. The boolean never reaches anywhere else, so
  `SETcc` + `MOVZX EAX, AL` (and the `TEST RAX, RAX` the general path adds) were
  pure overhead: three instructions and a dependency hop in the branch's own
  chain. A comparison inside `and`/`or`/`not` is still a value and keeps the
  materialising path, and both operands are still evaluated left to right with
  a faulting left winning, exactly as before.

### 10.2 Fail-closed behaviour

Both passes are gated by the same Linux-only `_optimize_operands` flag the
N2.2/N2.4/N2.5 operand work uses, so Ring3 and kernel emission cannot reach
them; `test_ring3_and_kernel_emission_never_runs_these_passes` proves that by
making the shared leaf loader raise and requiring both artifacts to build
unchanged. `_is_leaf` and `_emit_leaf` are two halves of one predicate, so a
construct that is not a single non-faulting load keeps the general spill path
instead of being encoded by guess. Evaluation order, fault order, width
normalisation and the zero-divisor/array-bounds paths are unchanged, and the
tests assert the fault order around a swapped operand directly.

### 10.3 Evidence

**Instruction mix** of the extracted `mix` function of the
[compute fixtures](../benchmarks/compute/README.md), Linux emitter, before →
after. "Spill pair" counts `PUSH`/`POP` instructions other than the prologue's
`RBP` and the callee-saved home save/restore.

| Workload | `.text` bytes | instructions | spill pairs |
| --- | ---: | ---: | ---: |
| `mix` | 177 → 162 | 48 → 39 | 3 → 0 |
| `branch` | 141 → 132 | 35 → 32 | 0 → 0 |
| `array` | 192 → 182 | 51 → 45 | 2 → 0 |
| `calls` | 177 → 177 | 47 → 47 | 2 → 2 |

`calls` is unchanged because its argument list is lowered by the N2.4 inline
whitelist, which still assigns `R8`–`R11` after all arguments are evaluated.

**Timing** (TSC ticks per call, 100,000 calls, invariant TSC, CPU 2 affinity,
ABBA, 3 repeats per placement and 16 code placements 4 bytes apart, median over
placements). The placement sweep is not decoration: with byte-identical code
the same sweep returns per-placement ratios of 0.96–1.03, so only a shift
outside that band is reported as a change.

| Workload | N2.5 | N2.6 | ratio | placements faster |
| --- | ---: | ---: | ---: | ---: |
| `mix` | 603.0 | 596.6 | 0.993 | 13/16 |
| `branch` | 549.8 | 481.5 | 0.881 | 16/16 |
| `array` | 357.2 | 350.2 | 0.980 | 13/16 |
| `calls` | 277.8 | 280.3 | 1.001 | 7/16 |

`branch` is the workload the change is about: its body is short enough that the
comparison's materialised boolean sat in the loop-carried dependency chain, so
removing it is worth 12% consistently at every placement. `mix` and `array`
move by about the size of the operand spill they lose, and `calls` is unchanged.
No workload is claimed to have closed the gap to GCC.

**No GCC column on this host.** The measurement host has no C toolchain, so
`scripts/benchmark_compute.py` (which needs `gcc`/`objcopy` for its driver) was
not run; the direct side was timed with a hand-assembled driver that calls the
byte-exact extracted function and checks an independent Python oracle checksum
on every run. The GCC differential suite runs in CI. Reproduce on an allowed
GCC host with isolated checkouts of the two revisions:

```sh
for workload in mix branch array calls; do
  taskset -c 2 python3 scripts/benchmark_compute.py --workload "$workload" --htmlk-only \
    --calls 50000 --trials 9 --out "/tmp/$workload.json"
done
```

**Artifacts.** The 23 accepted Linux example images rebuild: `.text` 10,163 →
9,886 bytes (−2.73%), ELF bytes −288 in total, 13 images changed and 10
byte-identical, and no image grew. All 6 accepted Ring3 HKEX user images and all
13 kernel objects are byte-identical.

**Regression tests** (`tests/test_native_backend.py`, section "Operand-oriented
lowering and fused compare-and-branch (N2.6)"): the emitted bytes of the
leaf-first form and the 5-byte spill it removes, source order kept for every
non-commutative operator, the exact 9-byte saving per fused comparison and its
presence for both an `if` and a `while` test, comparisons under
`and`/`or`/`not` unchanged, Ring3/kernel immunity, a randomized leaf-left matrix
over both widths and both signednesses against a Python oracle, a statically
indexed element as a leaf, fault order around a swapped operand (exit 65/66 with
their stderr markers), all six comparisons over the signed/unsigned boundary
values, and a fused `while` test that still honours `<max>`, `<continue>` and
`<break>`.

### 10.4 Not included, and measured

A loop counter homed in `RBX` (the one callee-saved register the local
selection leaves free) and a rotated `<repeat>` tail with one branch per
iteration were both implemented and measured against this change, and neither
is included: on the same protocol they moved `branch` by a further 3% and
`array` by −2 to −3%, i.e. inside the placement variance above, while adding a
frame-layout change and an ABI-visible save/restore. Loop counters, loop
indices, nested declarations and arrays still use their slots, and array
elements with a computed index still round-trip memory.

### 10.5 What N2.6 does not claim

This is still not a register allocator: there is no live-range analysis, no
spilling policy, no copy propagation and no scheduling (constant folding and
strength reduction arrive later, §12), and only the two instruction-level
decisions above exist. Comparisons under boolean
operators and `not` still materialise a boolean, non-commutative operands still
spill through the expression stack, and `calls` shows no gain. The measured gap
to GCC is not closed by this slice, and no whole-program, kernel, Ring3, QEMU or
physical-hardware performance claim is made here.

## 11. N2.7 — statically indexed array elements in registers, and adjacent store-to-load forwarding

Linux only, delivered on top of N2.5/N2.6 ([#189](https://github.com/Eun-si123/html-kernel-os/pull/189),
[#192](https://github.com/Eun-si123/html-kernel-os/pull/192), merges `4501e0b`,
`9dff873`). No IR, ABI, budget, workflow, site or LSP change. The Ring3 and
kernel emitters are not touched: their artifacts identify as N3.0/N4.0 and stay
byte-identical (§11.3).

This is the item N2.6 left open for the array workload (§10.4), and it is also
the honest answer to it: the two decisions below remove the array function's
memory traffic entirely and shrink the corpus, but they do **not** move the
measured time on any of the four compute fixtures on this host (§11.3).

### 11.1 Rule

Two decisions, both taken from the IR shape alone and both valid only where the
program's own rules make them unobservable.

* **Statically indexed elements live in registers.** An `<array>` element
  already occupies one 8-byte frame slot, and a literal index reaches it with a
  fixed displacement, so every store to it and every read of it is a memory
  operation on a slot that usually carries a loop value. Element `e` of an array
  declared in this body becomes a candidate when (a) *every* access to that
  array in the body is statically proven and literal, and (b) `e`'s weighted
  access count — the statement's loop multiplier, the same weight
  `_register_locals` uses — is at least two. Candidates are ranked by that
  count, then by declaration order, then by element index, and take the first
  registers of `ARRAY_REGISTERS = R12, R13, R14, R15, RBX` that no scalar home
  already owns; §9 keeps `R12`–`R15` for scalars first, so scalar selection is
  unchanged. `RBX` is reached only when a hot array needs a fifth home, which is
  the case §10.4 measured a merely homed loop counter could not repay — a
  scalarized element removes a store, a load and the loop-carried dependency
  through both. Every element without a home keeps its slot, and the array's
  slot block stays reserved either way, so no other binding's displacement
  moves. A computed index addresses an arbitrary element and a register cannot
  be indexed, so one such access keeps the whole array in memory. This is a
  fixed home per element with no live-range analysis: two elements never share
  a home, and two bindings never share a home.
* **Adjacent store-to-load forwarding.** After a store of `RAX` to a location (a
  scalar's slot or home, or a static array element) and after any load of such a
  location into `RAX`, the emitter records that `RAX` holds that location's
  value *together with the current code length*. A later load of the same
  location into `RAX` is dropped when the emitted code has not grown since.
  Code length never shrinks, so any instruction in between — a branch, a call, a
  push, a comparison — ends the fact by construction, and no individual write to
  `RAX` has to be tracked to keep the rule sound. What it removes is the pair a
  statement boundary used to leave behind: `MOV R12, RAX` (the store) followed
  by `MOV RAX, R12` (the next statement's reload of the same value).

### 11.2 Fail-closed behaviour

Both decisions sit behind the same Linux-only `_optimize_operands` flag the
N2.2/N2.4/N2.5/N2.6 work uses: element selection is only consulted when the
frame builder is asked for register locals, and `_forwarded_load` refuses to
answer when the flag is off, so a Ring3 or kernel image cannot reach either.
`test_ring3_and_kernel_emission_never_runs_these_passes` makes
`_array_element_homes` raise and still requires both artifacts to build
unchanged, and the gate itself is pinned by a direct `_forwarded_load` check on a
Ring3 generator.

`_static_element` is now the single predicate every static array access goes
through — load, store, N2.6 leaf operand, and the N2.2 literal-offset path — so
a shape that is not a proven literal access keeps the general indexed lowering
with its runtime bounds check instead of being encoded by guess. An
out-of-range literal is still refused by the front end, and an element record
that contradicts the array type raises rather than emitting. Evaluation order
and fault order are unchanged: the stored value is still evaluated (and may
fault) before any store, the discarded literal index still cannot fault, a
dynamic access never sees a register home, and the zero-divisor and
array-bounds paths are byte-identical to N2.6 in the tests that reach them. An
array whose every element is homed skips its `REP STOSQ` zero fill — its slot
block is then never addressed — while a partially homed array keeps the fill and
zeroes its homes with `XOR r, r`.

### 11.3 Evidence

**Instruction mix** of the extracted `mix` function of the
[compute fixtures](../benchmarks/compute/README.md), Linux emitter, before →
after. "Frame memory" counts instructions that read or write a frame slot.

| Workload | `.text` bytes | instructions | frame memory |
| --- | ---: | ---: | ---: |
| `mix` | 162 → 156 | 39 → 37 | 5 → 5 |
| `branch` | 132 → 132 | 32 → 32 | 5 → 5 |
| `array` | 182 → 170 | 45 → 51 | 19 → 3 |
| `calls` | 177 → 177 | 47 → 47 | 9 → 9 |

`array` is the workload the change is about: its loop body drops from 19 to 17
instructions and from 18 frame accesses to one, which is the loop counter. The
function's instruction count still rises by six because it now saves and
restores five callee-saved registers and zeroes four element homes once per
call. `branch` and `calls` hold no qualifying array and no adjacent
store-to-load pair, so their bytes are unchanged — which is what makes them the
control for the timing below.

**Timing** (TSC ticks per call, 100,000 calls, invariant TSC, CPU 2 affinity,
ABBA, 3 repeats per placement and 16 code placements 4 bytes apart, median over
placements). `branch` and `calls` are byte-identical between the two revisions,
so their rows are the noise band of this protocol, not a change.

| Workload | N2.6 | N2.7 | ratio | placements faster |
| --- | ---: | ---: | ---: | ---: |
| `mix` | 627.4 | 627.3 | 1.000 | 8/16 |
| `branch` | 505.8 | 508.0 | 1.002 | 7/16 |
| `array` | 353.2 | 349.7 | 0.996 | 9/16 |
| `calls` | 292.6 | 293.5 | 1.003 | 6/16 |

**The result is that no workload moves.** Per-placement ratios span 0.960–1.014
for `array` and 0.947–1.037 for the byte-identical controls, so a 0.996 median
with 9 of 16 placements ahead is indistinguishable from noise. The memory
traffic is gone, but on this host it was not what bounded the loop: the array
fixture's 64-round body is a chain of four dependent arithmetic operations per
round, and store-to-load forwarding in the store buffer had already hidden the
slot accesses behind it. This is reported as measured, not as a speedup. No GCC
column exists here either (the measurement host has no C toolchain); the
repository harness and the `gcc -O2` differential run in CI, which checks
behaviour, not speed.

**Artifacts.** The 23 accepted Linux example images rebuild: `.text` 9,886 →
9,811 bytes (−0.76%), ELF bytes −64 in total, 13 images changed (11 smaller, 2
larger by 6 and 2 `.text` bytes, neither of which grows its ELF) and 10
byte-identical. The two that grow are programs that touch each array element
once or twice and run the code once, the case where a home costs its zero fill
and its save/restore and saves nothing back. All 6 accepted Ring3 HKEX user
images and all 19 kernel objects that build stay byte-identical.

**Differential against the pass being off.** 500 generated programs (300 with a
single array at 2–8 elements over `u64`/`u32`/`i64`/`i32`, literal and computed
indices, loops, shifts and comparisons; 200 with two arrays, `break`/`continue`,
a shadowing array in each branch of an `if`/`else`, and a `while` whose test
reads an element) were compiled twice — once normally, once with
`_register_locals`, `_array_element_homes` and `_forwarded_load` disabled — and
executed. Exit status, stdout and stderr matched in all 500.

**Regression tests** (`tests/test_native_backend.py`, section "N2.7"):
selection of the four homes plus `RBX` and the sixth element staying in memory,
scalar homes never taken, one computed index keeping the whole array in memory,
determinism and the default-off frame, the exact `MOV R12, RAX` / forwarded
reload bytes, the full-home `REP STOSQ` skip against a partially homed array
that keeps it, an adjacent store/load pair dropped while a distant one comes
back (both an intervening store and an intervening load), Ring3/kernel immunity,
the compute fixture against an independent Python oracle, a 12-case random
matrix compared with the reference build, shadowed and branch-local arrays,
`break`/`continue` through homed elements, and both runtime faults (exit 65 and
66 with their stderr markers).

### 11.4 Not claimed

This is not scalar replacement of aggregates in general: an array with any
computed index keeps every element in memory, an element accessed fewer than
twice keeps its slot, more than five hot elements lose their homes past the
fifth, and the array's slot block is still reserved even when no element uses
it, so frames do not shrink. The forwarding rule sees only the instruction
immediately after its own store; a reload separated by any instruction is not
forwarded, and nothing is forwarded across a label or a branch. There is still
no live-range analysis, no spilling policy, no copy propagation and no
scheduling (constant folding and strength reduction arrive in §12). No timing
improvement is claimed, and no whole-program, kernel, Ring3, QEMU or
physical-hardware performance claim is made here.

## 12. N2.8 — constant folding and strength reduction of constant operands

Linux only, delivered on top of N2.5–N2.7 (#189, #192, #197; merges `4501e0b`,
`9dff873`, `c93432d`), as [#201](https://github.com/Eun-si123/html-kernel-os/pull/201),
merge `26df711`. No IR, ABI, budget, workflow, site or LSP change. The
Ring3 and kernel emitters are not touched: their artifacts identify as
N3.0/N4.0 and stay byte-identical (§12.3).

This is the first slice that changes *what* is computed rather than where the
operands live, and the first that moves the measured time on this host:
`array` −25%, `calls` −33%, `branch` −2%, `mix` unchanged (it uses none of the
forms).

### 12.1 Rule

Four decisions, all taken from the IR shape alone, all behind a Linux-only
`_optimize_constants` gate, and all arithmetically identical to the general
lowering on the language's own value rules.

* **Constant folding.** A `BinaryIR`/`UnaryIR`/`ConvertIR` subtree whose whole
  tree is constant is emitted as one `MOV` of its value instead of its work.
  The value is computed with the IR's own primitives — `compiler.ir._wrap` and
  `compiler.ir._truncating_divmod` — so a folded value cannot disagree with
  what the general path would compute: unsigned wrap, signed two's-complement
  wrap, truncating signed division, and the `shift >= width → 0` rule all match.
  Folding stops at anything effectful (a call, an array read) and at a division
  or remainder by a zero divisor, because that program's defined fault is
  observable and must still happen at run time.
* **Identities.** `x + 0`, `x - 0`, `x | 0`, `x ^ 0`, `x * 1`, `x / 1` and
  `x & (2**width - 1)` keep the operand and emit no arithmetic at all; `x * 0`,
  `x % 1` and signed `x % -1` emit a constant zero; signed `x / -1` emits the
  wrapping `NEG` the runtime path already special-cases. The left operand is
  still evaluated first, so a faulting operand still faults in source order. A
  mask that is not the full width of its type is *not* an identity and keeps the
  general path.
* **Strength reduction.** With a literal right operand: `x * 2**k` becomes
  `SHL x, k` (wrapping multiplication by a power of two *is* a left shift on
  two's complement, at both widths); `x * 3`, `x * 5` and `x * 9` become one
  `LEA RAX, [RAX+RAX*scale]`; unsigned `x / 2**k` becomes `SHR` and unsigned
  `x % 2**k` becomes `AND (2**k - 1)`, so neither carries the divisor test, the
  fault call or `DIV`; signed `x / 2**k` becomes the bias-then-`SAR` sequence
  and signed `x % 2**k` the bias-then-mask-then-`SUB` sequence that a C compiler
  also emits for a truncating definition. A mask above an `imm32` (a `u64`
  remainder by `2**32` or more) is produced by shifting the wanted bits up and
  back down again rather than by a second `MOV`-`AND` pair.
* **A cast/evaluated side is charged at its value, not as a subtree.** A
  constant operand on the *right* of any binary operation is replaced by its
  literal, so it becomes the instruction's immediate instead of a loaded value.
  A constant operand on the *left* of a **commutative** operation trades places
  with the right: the literal cannot fault or call, so lowering the right side
  first changes nothing observable, and the literal is then applied as the
  immediate (or its strength-reduced form). Non-commutative operators keep
  their source order unconditionally, exactly as §10 requires.

### 12.2 Fail-closed behaviour

All four decisions sit behind `_CodeGen._optimize_constants`, which is the same
Linux-only condition as `_optimize_operands`, and reach Ring3 or kernel
emission never: `test_ring3_and_kernel_artifacts_ignore_this_pass` makes
`_constant_value`, `_constant_operand` and `_reduced_binary` raise and requires
both artifacts to build unchanged. `_reduced_binary` returns no form at all for
a shape it cannot prove — a non-power-of-two divisor, a negative multiplier, a
partial mask, a divisor expression that folds to zero — so those keep the
existing immediate or general path instead of being encoded by guess. A zero
divisor still reaches the same helper, marker and exit status 65; the
array-bounds path is untouched; evaluation and fault order are unchanged
because the left operand is always lowered first and a folded or swapped
operand is by construction non-faulting.

### 12.3 Evidence

**Instruction mix** of the extracted `mix` function of the
[compute fixtures](../benchmarks/compute/README.md), Linux emitter, before →
after. `IMUL` and `IDIV` count the operations a dependency chain can wait on;
`LEA` counts the one-cycle replacements.

| Workload | `.text` bytes | instructions | `IMUL` | `IDIV` | `LEA` |
| --- | ---: | ---: | ---: | ---: | ---: |
| `mix` | 156 → 156 | 37 → 37 | 2 → 2 | 0 → 0 | 0 → 0 |
| `branch` | 132 → 132 | 32 → 32 | 1 → 0 | 0 → 0 | 0 → 1 |
| `array` | 170 → 170 | 51 → 51 | 1 → 0 | 0 → 0 | 0 → 1 |
| `calls` | 177 → 177 | 47 → 47 | 2 → 0 | 0 → 0 | 0 → 2 |

Byte counts do not move because `IMUL r64, r64, imm8` and `LEA r64, [r64+r64*2]`
are both four bytes; what changes is the latency of the operation, and `mix`
(no eligible form) is the control row.

**Timing** (TSC ticks per call, 200,000 calls, invariant TSC, CPU 2 affinity,
ABBA, 3 repeats per placement and 16 code placements 4 bytes apart, median over
placements; host AMD EPYC 9R14, Linux 6.12.118, load average 0.8; the N2.7
column is `main` at `0bf95b5`, whose compiler #199 does not change). The rows
whose code is byte-identical (`mix`, and `branch`/`array`/`calls` in size) are
not noise-free, so the range and the per-placement win count are reported with
the median.

| Workload | N2.7 | N2.8 | ratio | placements faster | range |
| --- | ---: | ---: | ---: | ---: | --- |
| `mix` | 595.7 | 597.5 | 1.002 | 6/16 | 0.981–1.019 |
| `branch` | 489.1 | 473.5 | 0.980 | 14/16 | 0.954–1.014 |
| `array` | 338.5 | 253.3 | 0.746 | 16/16 | 0.739–0.768 |
| `calls` | 282.0 | 190.7 | 0.671 | 16/16 | 0.644–0.687 |

`array` and `calls` are the workloads the change is about: both carry a
multiply by three in their loop-carried dependency chain, and a 3-cycle `IMUL`
becomes a 1-cycle `LEA` there. Both results reproduced in a second, independent
run at 100,000 calls (0.744 and 0.670). `mix` is unchanged, which is the honest
control: it has no foldable, identity or strength-reducible operand, so its
spread (0.981–1.019, 6/16) is this protocol's noise band on this host.
`branch` moves only where the odd arm (the `* 3`) is taken, which is why its
gain is small and its range still crosses 1.

**Per-form bytes.** One-expression programs (`<let x=12345>` plus one printed
expression), whole-image `.text`, N2.7 → N2.8. Division forms lose the divisor
test, the fault call and `IDIV`; identities lose the immediate operation; a
constant expression loses its whole computation.

| Form | `.text` bytes | emitted as |
| --- | ---: | --- |
| `x * 3` / `* 5` / `* 9` | 133 → 133 | `LEA` (3-cycle `IMUL` → 1-cycle `LEA`) |
| `x * 2**32` | 143 → 133 | `SHL` instead of `MOV`+`IMUL imm32` |
| `x / 8` (`u64`) | 254 → 133 | `SHR` |
| `x % 8` (`u64`) | 257 → 133 | `AND 7` |
| `x / 16` (`u32`) | 256 → 135 | `SHR` |
| `x % 16` (`u32`) | 259 → 135 | `AND 15` |
| `x / 8` (`i64`) | 340 → 215 | `SAR RDX,63` + `SHR` + `ADD` + `SAR` |
| `x % 8` (`i64`) | 345 → 218 | bias + `AND` + `SUB` |
| `x / -1` (`i64`) | 340 → 200 | `NEG` |
| `x % -1` (`i64`) | 345 → 202 | `MOV 0` |
| `x + 0` / `x * 1` | 133 → 129 | nothing after the operand |
| `x * 0` | 133 → 134 | `MOV EAX, 0` (one byte more than `IMUL imm8`) |
| `(2 + 3) * 4` | 144 → 136 | one `MOV RAX, 20` |
| `1000 / 7 * 3` | 265 → 136 | folded; no fault helper in the image |

**Artifacts.** The 23 accepted Linux example images rebuild: `.text` 9,811 →
9,403 bytes (−4.16%), ELF bytes −437 in total, 8 images smaller
(`division-kernel.html` 1,018 → 788, `html-tcc-stress.html` 427 → 306,
`signed-bits-kernel.html` 969 → 951, `math-kernel.html` 319 → 304,
`m2-exercises-kernel.html` 789 → 775, `block-locals.html` 499 → 495,
`framebuffer-kernel.html` 253 → 249, `while-kernel.html` 565 → 563), 15
byte-identical and none larger. All 6 accepted Ring3 HKEX user images and all
19 kernel objects are byte-identical (`test_ring3_and_kernel_artifacts_ignore_this_pass`).

**Differential against the pass being off.** 300 generated programs — one to
four nested operations over `u32`/`u64`/`i32`/`i64` with constants from 0 to
`2**63`, plus 64-round loops over every strength-reduced constant, a static
element multiply inside a loop, and an array program — were compiled twice, once
normally and once with `_constant_value`, `_constant_operand` and
`_reduced_binary` disabled, and executed. Exit status, stdout and stderr
matched in all 300 and 157 of them were smaller with the pass on. Every
reduced form was also checked against an independent Python model: 500+
literal cases (constant folding and each strength-reduced operator at both
widths and both signednesses) in the suite, and a wider 10,831-case sweep
against the same model during development.

**Regression tests** (`tests/test_native_backend.py`, section "N2.8"): which
shapes are reduced and which are refused (power-of-two multiply/divide/remainder
at every width and sign, 3/5/9, identities, partial masks, negative and
non-power-of-two multipliers, a computed zero divisor), the exact bytes of every
form (`LEA`, `SHL`, `SHR`, `AND`, the wide-mask shift pair, the signed bias
sequence, `NEG`, the absent `IDIV` and fault helper, the `-4` bytes of an
identity, the single `MOV` of a folded tree), determinism, the folding of wrap,
truncation and overshift, the `INT_MIN` and `INT_MIN % -1` cases through the
reduced forms, a zero divisor still exiting 65 with its stderr marker, the four
compute fixtures against a reference build, Ring3/kernel immunity, and that the
whole example corpus shrinks without any image growing.

### 12.4 Not claimed

Division by a *non*-power-of-two constant still uses `IDIV`; there is no
reciprocal ("magic number") multiplication, no loop-invariant code motion (a
constant operand inside a loop is still materialised on every iteration, which
is why `mix` — two `MOV`-imm64 + `IMUL` per round — does not move), no copy
propagation, no common-subexpression elimination, and no scheduling. The
constant-operand swap of §12.1 applies only to the five commutative operators.
`x * 0` is the one shape whose image grows, by one byte (`MOV EAX, 0` is five
bytes where `IMUL r64, r64, imm8` was four), and no corpus program contains it.
Division forms have **no timing row**: the repository harness
(`scripts/benchmark_compute.py`) refuses a function whose fixups reach the
fault helpers, which is the same reason the `array` fixture uses statically
in-range indices — so the division evidence here is artifact size and
instruction mix only. There is no GCC column on this host (no C toolchain), no
QEMU, kernel, Ring3, whole-program or physical-hardware timing, and the
measured gap to GCC is not claimed to be closed.

## 13. N2.9 — register-direct operands, register loop counters and a wide-literal pool

Linux only, delivered on top of N2.5–N2.8 (#189, #192, #197, #201; merges
`4501e0b`, `9dff873`, `c93432d`, `26df711`). No IR, ABI, budget, workflow, site
or LSP change, and the Ring3 and kernel emitters are untouched: all 6 accepted
Ring3 `HKEX` user images and all 15 kernel objects are byte-identical (§13.3).

This slice is about the two things the accumulator model still did by hand: it
copied an operand that already lived in a register, and it kept a loop counter
and a repeated 64-bit constant in memory or in a fresh `MOVABS` at every use.

### 13.1 Rule

Five decisions, all behind the existing Linux-only `_optimize_operands` gate (the
same condition N2.6–N2.8 use), all with the previous encoding as their fallback.

* **Register-direct operand.** `_CodeGen._homed_operand` returns a register that
  already holds an operand's value — a register scalar home (N2.5), an element
  of a statically indexed array in a register (N2.7), or a pooled literal — and
  the caller passes it to `alu_rr`/`imul_rr` instead of copying through `RCX`:
  `MOV RCX,R12; XOR RAX,RCX` becomes `XOR RAX,R12`. Nothing is emitted by the
  lookup itself, so evaluation order, faults and every other register are
  unchanged. `SHL`/`SHR` and `DIV`/`MOD` keep the `RCX` path because the
  encoding requires the count in `CL` and the divisor in `RCX`, and `RAX` is
  never returned because it is the accumulator.
* **Loop counters in registers.** `_Frame.counters` gives a bounded
  `<repeat>`/`<while>` counter a callee-saved register nobody else holds, and
  the loop emits `CMP reg, count` / `INC reg` instead of `CMP [rbp-x], count` /
  `ADD [rbp-x], 1`. `ADD [mem], 1` is a load, an add and a store on a
  dependency chain that runs once per iteration; a register home removes the
  round trip and shortens the chain. The counter is saved and restored exactly
  like a homed local (`_Frame.stored_registers`), and a loop with no register
  left keeps its slot, so no frame displacement moves.
* **Wide-literal pool.** `_Frame.constants` homes a literal that no
  sign-extended imm32 encodes and that the expanded program uses at least twice
  (`_constant_pool_homes`, ranked by weighted use count then first appearance).
  The prologue loads it once with `MOVABS`, and every use names the register:
  a ten-byte `MOVABS RCX, imm64` plus a copy becomes a three-byte register
  operand. A literal only earns the home when the encoding can actually name
  it: a shift count or divisor is excluded, and a literal inside a constant
  subtree is counted as the *folded* value N2.8 emits, not as itself.
* **Masked equality.** `(x & mask) == 0` and `!= 0` lower to one
  `TEST r64, imm32` (`_emit_masked_test`): `AND` already set the flags from its
  result, so the following test asked the same question twice. Only an equality
  against a literal zero qualifies, only a mask whose sign-extended imm32 is the
  exact 64-bit value (the same rule every other immediate follows), and the
  masked side is still lowered once, in the same order.
* **Zero comparison.** `CMP r64, 0` becomes `TEST r64, r64`, which leaves
  `ZF`/`SF`/`PF` identical and clears `CF`/`OF` for every condition this backend
  selects, four bytes shorter.

### 13.2 Fail-closed behaviour

Every decision sits behind `_optimize_operands` and reaches Ring3 or kernel
emission never: `test_ring3_and_kernel_never_run_the_new_passes` makes
`_loop_counter_homes` and `_constant_pool_homes` raise and requires both
artifacts to build unchanged. The frame builder homes counters and literals only
when the caller asks for it, which is the same flag that keeps every other
selection off the Ring3/kernel path. A value that is not already in a register
keeps the `RCX` copy; an operand of a shift or a division keeps `RCX`; a mask or
a pool candidate the encoding cannot express keeps the general path; a loop that
finds no free callee-saved register keeps its slot. No new register class is
introduced: counters and pooled literals use the same callee-saved set the ABI
already requires this backend to preserve, so a call or a helper cannot clobber
them. Ancestor frames (`_Frame` of an inlined body) have no counters and no
pool, so an inlined expression keeps its previous encoding exactly.

### 13.3 Evidence

**Instruction mix** of the extracted function of the
[compute fixtures](../benchmarks/compute/README.md), N2.8 → N2.9. The loop body
is the instruction count between the loop head and its backward jump, which is
what actually runs 64 times per call.

| Workload | `.text` bytes | loop-body instructions | what changed |
| --- | ---: | ---: | --- |
| `mix` | 156 → 155 | 22 → 18 | 3 pooled constants, `XOR RAX,R12`, register counter |
| `branch` | 132 → 128 | 12 → 11 | `TEST R12,1`, pooled constant, register counter |
| `array` | 170 → 158 | 20 → 16 | element homes as operands (counter keeps its slot: all five callee-saved registers hold elements) |
| `calls` | 177 → 170 | 22 → 18 | inlined operand from `R9`, register counter |

**Timing**, same host, same driver, four compiler revisions from their own
worktrees in a pyramid order (N2.0 A, N2.4 A, N2.8 A, N2.9 A, N2.9 B, N2.8 B,
N2.4 B, N2.0 B), 21 trials per backend per run, 50,000 calls × 64 rounds, seed
20261212, CPU affinity 3. Host AMD EPYC 9R14 (4 vCPU guest), Linux
6.12.118-guest-1.2; a dependent-add chain measured 3.66 GHz during the session.
This is the first N2.x row set measured with GCC, G++ and Rust on the same host
(the previous host had no C toolchain); the Debian 14.2.0 G++/GCC and rustc
1.93.1 packages were extracted into a local root because the image ships none,
and every trial of every backend matched the independent Python oracle.

| Workload | N2.0 | N2.4 | N2.8 | N2.9 | gcc -O2 | N2.8→N2.9 | N2.0→N2.9 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `mix` (ms) | 11.465 / 11.462 | 11.370 / 11.431 | 11.457 / 11.614 | 11.380 / 11.495 | 11.37–11.54 | −0.9% | −0.2% |
| `branch` (ms) | 12.215 / 12.250 | 10.850 / 10.557 | 8.640 / 8.604 | 7.721 / 7.723 | 6.61–6.62 | −10.4% | −36.9% |
| `array` (ms) | 12.472 / 12.483 | 6.765 / 6.699 | 4.753 / 4.768 | 4.425 / 4.429 | 4.41–4.45 | −7.0% | −64.5% |
| `calls` (ms) | 9.657 / 9.682 | 5.237 / 5.273 | 3.610 / 3.609 | 3.608 / 3.597 | 3.50–3.53 | −0.2% | −62.8% |

`mix` quotes its dedicated 31-trial re-run because the pyramid's two `mix`
rounds drifted with the host load; `mix` and `calls` differences are inside the
noise, and are reported as no measurable change rather than as a speedup.
`mix` is exactly its own arithmetic chain (13 cycles per 64-round iteration =
`SHR`+`XOR`+`IMUL` twice plus `SHR`+`XOR`+`ADD`) and every backend — this
emitter, GCC, G++ and rustc — sits on that floor, which is why the 22.02 ms →
11.74 ms pair recorded on the Ryzen 5 5625U is not reproduced here: on this
microarchitecture a spilled loop-carried value is forwarded without extending
the chain. Per-iteration cycles for N2.9 are 13.0 / 8.8 / 5.1 / 4.1 against GCC's
13.0 / 7.6 / 5.0 / 4.0. `branch` remains 1.17× GCC because GCC keeps `v` in one
register and updates it in place while this emitter copies through `RAX` and
back for each `<set>`; that needs a destination-directed lowering this module
does not have, and it is not part of N2.9. [Raw report](../benchmarks/compute/n29-20261213.json).

**Artifacts.** The 25 accepted Linux example images rebuild: `.text` 10,681 →
10,428 bytes (−2.37%), 18 images smaller (`m2-exercises-kernel.html` −27,
`block-locals.html` −26, `branch-budget.html` −23, `while-kernel.html` −22,
`signed-bits-kernel.html` −18), 7 byte-identical and none larger. The 6 accepted
Ring3 `HKEX` user images and 15 kernel objects are byte-identical
(`test_ring3_and_kernel_never_run_the_new_passes`). The pool's first version
grew `division-kernel.html` by 10 bytes by homing a literal that only appeared
inside a constant subtree N2.8 folds away; the rule now counts the folded value,
so that image is back to its N2.8 size — the measured fixtures' function bytes
(155/128/158/170) are the same before and after that correction, which is what
keeps the timing rows above valid.

**Differential against the passes being off.** 450 generated programs across
three seeds — `u64`/`u32`/`i64`/`i32`, arrays of 2–4 elements with mixed
register/slot homes, `<repeat>` and `<while>` loops with `break`/`continue`,
`<if>`/`<else>` over masked and ordering comparisons, wide literals from
`2**31` to `2**64-1` — were compiled twice, once normally and once with
`_loop_counter_homes`, `_constant_pool_homes`, `_homed_operand`,
`_emit_masked_test` and `_emit_constant_homes` disabled, and executed. Exit
status, stdout and stderr matched in all 450.

**Regression tests.** `tests/test_native_x86_n29.py` (28 tests): which loops and
literals earn a home and which keep their slot, determinism, the exact bytes of
a register counter (`CMP reg`/`INC reg`, no `CMP [rbp-x]`/`ADD [rbp-x]`), one
prologue `MOVABS` per pooled literal and its use as the operand, a homed local
and a homed element as the source operand, a slot-bound operand still on `RCX`,
shift/division counts still on `RCX`, the masked `TEST` and its four refusals
(non-imm32 mask, ordering comparison, non-zero right side, Ring3/kernel), plus
executed results against an independent Python model for 6 masks × 6 values,
wide-literal arithmetic at both signednesses and `break`/`continue`. The
existing byte assertions in `tests/test_native_backend.py` that pinned the old
`MOV RCX,R12` sequence, the four-register `stored_registers()` tuples and the
`0x41`-prefixed prologue bytes were updated to the new encoding with the same
intent (N2.6/N2.7/N2.8 did the same for their own sequences).

### 13.4 Not claimed

This is not a register allocator: a home is a fixed place per binding, chosen
once per frame, with no live-range analysis, and nothing here spills or
re-colours anything. Loop control is unchanged in shape (a head compare and a
tail increment), so a countdown loop and a fused compare-and-branch tail are not
included. There is no destination-directed lowering, which is the remaining
`branch` gap. `calls` does not pool the constant of an inlined body, because the
inline frame carries no pool. No QEMU, kernel, Ring3, whole-program or
physical-hardware timing claim is made, frequency and sibling contention are not
controlled, and the GCC/G++/Rust columns are locally extracted Debian and
rustc-dist packages rather than the host distribution's build.

## 14. N2.10 — array indexes the IR proves in range carry no runtime bounds check

Linux only, delivered on top of N2.5–N2.9 (`4501e0b`, `9dff873`, `c93432d`,
`26df711`, `7b52402`). No IR, ABI, budget, workflow, site or LSP change. The
Ring3 and kernel emitters are untouched: the pass sits behind the same
`_optimize_operands` gate as N2.6–N2.9, so every accepted Ring3 `HKEX` image
and every kernel object stays byte-identical.

Up to N2.9 only an index the *front end* could prove from a literal skipped the
bounds check: the checker marks every other access `RUNTIME_CHECKED`, so
`arr[i]` inside a loop whose bound the IR already knew still paid
`CMP index, length; JB ok; CALL fault_array_bounds` on every passing. That is
ten bytes of code and two instructions per access, per iteration.

### 14.1 Rule

`_proven_array_bounds` runs last in the Linux-only pass chain
(`_prune_constant_branches` → loop constants → invariant prefix → local CSE →
this) and returns the rewritten statements plus the identities of the accesses
whose check it proved unreachable. An index interval comes from four places,
each of which is part of the program's own meaning:

* a `<for>` counter's closed range `first .. first+count-1` inside that body
  (`<repeat>` has no index binding, so it contributes none);
* a test that is about to be taken: inside the body of `<while test="i < n">`
  or `<if test="i < n">` (with `n` a proven constant) the unsigned `i` is in
  `0 .. n-1`; `n > i` is the same fact spelled backwards. `<=`, `>=` and `>`
  are answered the same way, a signed test is not (a negative left side also
  satisfies it, and the guard traps on negatives);
* a `<let>`/`<set>` whose value this analysis can bound, so `i = i + 1` keeps
  counting from the range `i` had;
* an interval rule over the index expression: `x % k` is below `k` (unsigned),
  `x & m` is at most `m`, `x >> s` and `x << s` follow `x`, and `+ - *`
  combine the intervals of both sides.

Every rule is answered only while the mathematical result stays inside
`0 <= v < 2**31`. That single bound is what makes the analysis exact for
`u32`/`u64`/`i32`/`i64` alike: no two's-complement wrap can occur, so the value
this analysis reasons about is the value the CPU computes, and the 32-bit
`CMP index, length` the guard uses compares the same number.

Facts are dropped where they stop being true, never where they are merely
uninteresting: a `<set>` replaces the range with whatever its new value proves
(`i = (i + 4) / 2` proves nothing, so the fact dies), writes in a branch drop
the fact after that `if`, writes in a loop body drop it after that loop, and a
bound test refines only the body or branch it governs. An access is tagged only
when its whole proved interval fits `0 <= v < length`.

Two rewrites, both reusing lowering that already existed:

* a tagged access keeps `RUNTIME_CHECKED` — the emitter still knows the index
  is a stable register — and only skips `_guard_index`;
* an index the proof pins to a single value becomes a literal with
  `STATIC_IN_RANGE`, which the static element path (§11) already lowers as a
  register move or a frame slot with no index arithmetic at all.

### 14.2 Where the bytes went

All 46 Linux-accepted examples, whole-image `.text`, identical sources and
build flags, one machine:

| Fixture | runtime checks | `.text` |
| --- | --- | --- |
| `examples/algorithms/memory-pool.html` | 20 → 0 | 1968 → 1474 (−494) |
| `examples/algorithms/rule30.html` | 10 → 2 | 1977 → 1817 (−160) |
| `examples/starters/total.html` | 2 → 0 | 382 → 248 (−134) |
| `examples/ergonomic-program.html` | 2 → 0 | 382 → 248 (−134) |
| `examples/algorithms/crc32.html` | 1 → 0 | 607 → 493 (−114) |
| `examples/algorithms/sort-search.html` | 9 → 5 | 1142 → 1062 (−80) |
| `examples/algorithms/hash-table.html` | 11 → 7 | 1380 → 1300 (−80) |
| `examples/algorithms/fibonacci.html` | 6 → 2 | 676 → 596 (−80) |
| `examples/algorithms/xoshiro256.html` | 5 → 2 | 2615 → 2555 (−60) |
| `examples/algorithms/graph-bfs.html` | 9 → 5 | 1024 → 966 (−58) |
| `examples/array-kernel.html` | 1 → 0 | 491 → 437 (−54) |
| `examples/algorithms/tiny-cpu.html` | 18 → 16 | 1875 → 1835 (−40) |
| `examples/algorithms/ring-buffer.html` | 5 → 3 | 931 → 891 (−40) |
| **46 examples** | **131 → 67** | **30997 → 29261 (−1736, −5.6 %)** |

18 of the 46 images shrank and none grew. The checks that remain are the ones a
runtime value can genuinely violate: 64 of 131 (49 %) were proven redundant,
the other 67 keep their `CMP/JB/CALL` because the index depends on data the IR
cannot bound.

Two fixtures that put an array walk in the hot path, timed as whole processes
(`min` of 40 alternating runs each, user+system CPU from `wait4`, same machine,
same load): an eight-element `<for>` accumulation loop inside 64 × 16 outer
turns went from `.text` 416 to 282 bytes (−32 %) and from 53.0 µs to 51.0 µs
(−3.8 %). Process start-up dominates such a run, so the whole-loop figure
understates the change in the loop body; no claim is made beyond this fixture.

### 14.3 Evidence

**Differential against the C backend and against the pass being off.** 1133
randomly generated programs over 13 seeds, all from the final build (`u64`,
`u32`, `i64` and `i32` arrays of 1–8 elements; `<for>`, `<repeat>`, `<while>`
and `<if>` over those arrays; index expressions drawn from literals, counters,
`± const`, `% length`, `& mask`, shifts and mixed `+ - * /` arithmetic;
single-return functions; wide and negative literals) were built three ways —
this backend, this backend with `_proven_array_bounds` replaced by the identity,
and the unchanged C backend — and executed. Exit status, stdout and stderr
matched in every program for the two native builds: no program changed meaning
because a check was removed. 564 of the 1133 had their code actually changed by
the pass and 426 ended in the array-bounds fault (691 completed normally and 16
divided by zero), so both the removal and the surviving check are exercised.

One program from an earlier batch of the same generator disagrees with the C
backend while both native builds agree with each other: an out-of-range store
whose *value* divides by zero. The C backend evaluates the value first and
reports `65`; both native builds check the index first and report `66`. That
difference reproduces unchanged on `origin/main` with this pass disabled and is
out of scope here (and it is why the fuzz run classifies "both native builds
agree, C differs" separately from "the pass changed behaviour").

**Existing proofs.** `python3 scripts/test_native_linux.py` passes end to end:
every Linux example matches the C backend's stdout, stderr and exit status, the
two fault paths still fire with `65`/`66` and their stderr markers, and rebuilds
are byte-identical.

**Regression tests.** `tests/test_native_proven_bounds.py` (22 tests): which
accesses are tagged and which keep their check for the neighbouring boundary
case (one past the end, `i + 1` at the end of a full loop, `% 5` into a
four-element array, a `(i + 4) / 2` index that has no rule, a constant index
that must take the static path), facts killed by a `<set>` with no provable
range, by a write inside a branch, and by a write inside a loop body, `<for>`
ranges that start at their own `from` value, determinism, Ring3 and kernel
byte-identity with the pass on and off, executed agreement with the
unoptimised lowering, the boundary fault still firing, and a bounded random
self-differential over 24 length/span/style fixtures. Every encoding assertion
counts emitted `_guard_index` calls rather than pinning instruction bytes, so
the test states the contract instead of the encoding. The suite was challenged
with six deliberately wrong implementations (off-by-one proof, checks never
skipped, stale facts kept after a `<set>`, after a branch and after a loop,
`<for>` assumed to start at zero); each one fails at least one test.

Two fixtures in `tests/test_native_indexed_store.py` used a literal index and
now take the static path by design, so they produce their index through a call
to keep asserting the runtime-checked encoding they are about.

### 14.4 Not claimed

This is not value-range analysis in general and not a bounds-check optimizer for
data-dependent indexes: an index read from an array element, a parameter, a
call result or a division keeps its check, and `<while>`/`<for>` bounds that are
themselves only known at run time prove nothing. Nothing is hoisted out of a
loop — a check that survives is re-executed where it was. The pass is Linux
only by the same gate as N2.5–N2.9, so no Ring3, kernel, browser or
whole-program claim follows from it, and the timing above is one fixture on one
machine, with process start-up included rather than isolated.

## 15. N2.11 — no frame for a register-only leaf, and a branchless single-assignment `<if>`

Linux only, on top of N2.5–N2.10 (`0e1a0c8`). No IR, ABI, budget, workflow,
site or LSP change, and no new file: the work is inside
`compiler/native_x86.py`. Both changes sit behind the existing
`_optimize_operands` gate, so every accepted Ring3 `HKEX` image and every kernel
object stays byte-identical.

This slice answers the first, second and third items of the N5 "next round" list
in [PERFORMANCE.md](PERFORMANCE.md) — the per-call frame, the shared epilogue
`JMP`/return copy, and the per-statement register copies a data-dependent
`<if>` forces — and it measures first, so it also corrects one of those
hypotheses.

### 15.1 Rule

**A function whose every value lives in a register has no frame.** Until now
every emitted function opened with `PUSH RBP; MOV RBP, RSP; ADD RSP, -N` and
closed with `LEAVE`, because a frame slot is reached as `[rbp+disp32]`. When
`_make_frame` reserves no slot at all (`frame.size == 0`) nothing is ever
addressed through RBP, so the pushed frame, the reservation and `LEAVE` go away
and the epilogue is exactly the saved callee-saved registers plus `RET`.

**A parameter consumed by the leading `<let>` never reaches memory.**
`<function params="x:u64"><let name="v" value="x"/>` used to store `x` into its
slot in the prologue and load it straight back to copy it into `v`'s home: one
store, one load and one copy per call, and it was the slot that kept the whole
function framed. `_coalesced_parameter` accepts that shape only when all of the
following hold, and returns `None` otherwise:

* the body's first statement is a `<let>` whose entire value is the bare
  parameter (not a subexpression of one);
* that parameter is read exactly once in the whole body (`_variable_reads`), so
  nothing else can consume or outlive the argument register;
* the `<let>` itself is register-homed by `_register_locals`, so there is a home
  to move into;
* both types are scalar.

The argument register still holds the value when that first statement runs,
because the prologue emits only callee-saved pushes and constant-home loads
before it. The emitter then moves it once, `MOV home, RDI`, and the parameter
owns no slot.

**The final `<return>` does not jump, and the defensive zero is not emitted.**
The canonical parser requires a body to end in a top-level `<return>`, so its
`JMP` targeted the very next instruction: the value is emitted and the epilogue
falls through, which also retires the unreachable `MOV EAX, 0` that used to sit
between that jump and the return label.

**A one-assignment `<if>/<else>` becomes `CMOV`.** `_select_plan` accepts only
this shape: both arms are exactly one `<set>` of the same scalar binding, the
condition is a `CompareIR` (or `NOT` of one) over pure scalars, and neither arm
can fault, call or address a checked array element (`_select_pure`). The emitter
then evaluates the else value into `R8`, the taken value into `RDX`, leaves the
comparison in the flags, and selects with one `CMOVcc` into `RDX` before the
single store. Both arms are always evaluated, which is unobservable exactly
because the whitelist excludes every effect other than producing a value.

The reason is not instruction count. On the `branch` kernel the condition is the
parity of the loop-carried value, so the emitted `TEST`/`JNE` pair is a
data-dependent jump the predictor cannot resolve cheaply, and GCC's equivalent
function measures the same wall clock for the same reason. A hand-written
branchless arm of the identical two expressions measured 52.5 ns per call
against 136.2 ns for the branchy one and 135.4 ns for `g++ -O2` on the same
core in the same process (15 ABBA blocks, 50,000 calls each), which is what
justified implementing it rather than tuning the prologue further.

### 15.2 Where the bytes went

The eleven fixed compute kernels, exact function bytes this emitter produces,
before (`0e1a0c8`) and after:

| Workload | instructions | function bytes | stack operands | Jcc |
| --- | ---: | ---: | ---: | ---: |
| mix | 40 → 32 | 143 → 113 | 5 → 0 | 1 → 1 |
| branch | 29 → 24 | 110 → 82 | 5 → 0 | **3 → 1** |
| array | 45 → 43 | 144 → 134 | 6 → 6 | 1 → 1 |
| calls | 44 → 34 | 156 → 116 | 12 → 7 | 1 → 1 |
| compound | 33 → 25 | 136 → 106 | 5 → 0 | 5 → 5 |
| phases | 103 → 95 | 369 → 339 | 5 → 0 | 8 → 8 |
| dead-stores | 29 → 21 | 95 → 65 | 5 → 0 | 1 → 1 |
| loop-constants | 30 → 28 | 105 → 95 | 8 → 8 | 1 → 1 |
| invariant-prefix | 32 → 30 | 100 → 90 | 4 → 4 | 1 → 1 |
| local-cse | 29 → 25 | 97 → 79 | 9 → 7 | 1 → 1 |
| constant-branch | 24 → 16 | 78 → 48 | 5 → 0 | 1 → 1 |

`stack_operands` is the count of `(%rbp…)`/`(%rsp…)` operands in the function
(`scripts/bench_disasm.py`): eight of eleven now reach zero, which is the
acceptance criterion PERFORMANCE.md set for the frame work. The three that keep
a frame have a stack value that survives a call (`array` keeps its parameter
because §9's counter rule prefers the loop counter's home; `loop-constants` and
`invariant-prefix` keep loop-carried locals that do not fit the four scalar
homes).

The fourteen whole programs in `examples/algorithms/` (identical sources and
flags, one session): `.text` **17,530 → 17,263 bytes (−1.5 %)**, six shrank
(`xoshiro256` −95, `monte-carlo-pi` −85, `rule30` −46, `crc32` −23, `fibonacci`
−10, `tiny-cpu` −8) and eight are unchanged because their hot function keeps a
slot. Every program's stdout still matched its independent Python oracle on
every build, warm-up and timed launch.

### 15.3 Evidence

**Paired same-process A/B (the before/after claim).** The pre-change module and
the working tree each emit the fixture function's bytes; both are packaged into
one object and called alternately in one process, 15 ABBA blocks of 50,000 calls
per arm, every block's checksum checked against the Python oracle, taskset on
one core. This host's run-to-run noise is a few percent, so only a paired
comparison can attribute a change; median wall clock, after/before:

| Workload | before (ms) | after (ms) | ratio |
| --- | ---: | ---: | ---: |
| branch | 7.501 | 3.093 | **0.412** |
| compound | 9.653 | 9.222 | 0.955 |
| array | 5.354 | 5.267 | 0.984 |
| calls | 3.879 | 3.864 | 0.996 |
| mix | 12.407 | 12.383 | 0.998 |
| local-cse | 4.976 | 4.898 | 0.984 |
| invariant-prefix | 3.060 | 3.039 | 0.993 |
| constant-branch | 3.821 | 3.794 | 0.993 |
| phases | 3.874 | 3.888 | 1.004 |
| dead-stores | 4.161 | 4.169 | 1.002 |
| loop-constants | 3.964 | 4.001 | 1.009 |

Only `branch` moves outside the noise: **−58.8 %**, from 150 ns to 62 ns per
call. `compound` uses the same two arms under a compound `and`/`or` condition,
which this slice deliberately leaves as a branch (§15.4), and lands at −4.5 %,
inside what this host reproduces between sessions. The rest are arithmetic
chains with no unconditional work removed from the critical path, exactly as
§§13–14 predicted for per-call overhead. **The frame and epilogue work is a code
size and instruction-count change; it is not a speed change on these kernels**,
and PERFORMANCE.md's hypothesis that `branch`'s 11 % gap was per-call prologue
cost is the one measurement in this slice that did not survive.

**Direct against GCC, G++ and Rust on this host.** 50,000 calls × 64 rounds, 9
trials, order alternating forward/reversed, `gcc`/`g++` 14.2.0 `-O2`, `rustc`
1.100.1 `-C opt-level=2`, CPU 2, median of two interleaved passes:

| Workload | direct | gcc | g++ | rustc | direct/gcc | direct/g++ | direct/rustc |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| mix | 13.126 | 12.917 | 13.062 | 12.984 | 1.016 | 1.005 | 1.011 |
| branch | 3.353 | 7.673 | 7.617 | 7.989 | **0.437** | **0.440** | **0.420** |
| array | 5.590 | 5.331 | 5.270 | 5.231 | 1.049 | 1.061 | 1.069 |
| calls | 4.081 | 4.071 | 4.085 | 4.073 | 1.003 | 0.999 | 1.002 |
| compound | 9.887 | 9.074 | 9.069 | 9.706 | 1.090 | 1.090 | 1.019 |
| phases | 4.016 | 4.052 | 4.056 | 4.095 | 0.991 | 0.990 | 0.981 |
| dead-stores | 3.946 | 3.997 | 3.909 | 3.938 | 0.987 | 1.009 | 1.002 |
| loop-constants | 3.984 | 3.894 | 3.904 | 3.912 | 1.023 | 1.021 | 1.018 |
| invariant-prefix | 2.900 | 2.913 | 2.921 | 2.933 | 0.995 | 0.993 | 0.989 |
| local-cse | 4.856 | 4.904 | 4.880 | 4.113 | 0.990 | 0.995 | 1.181 |
| constant-branch | 3.853 | 3.818 | 3.759 | 3.763 | 1.009 | 1.025 | 1.024 |

The ±0.05 band on the last three columns is this shared guest's noise floor
between passes; within one pass the same rows reproduced to ±1.5 %. `branch` is
the only row that moves by more than that band, and it does so in every pass.

**Differential fuzz against the unchanged C backend.**
`scripts/test_native_fuzz.py` generates bounded random programs (`u64`/`u32`/
`i32` locals, `+ - * / % ^ & | << >>`, `and`/`or`/`not` conditions, `<repeat>`,
`<for>`, `<while>`, `<if>`/`<else>` including the select shape, single-return
functions with 0–2 parameters, guarded and unguarded divisions), compiles each
one with this backend and with the C backend plus `gcc -O2`, and requires the
same stdout, stderr and exit status. Two seeds of 1,200 cases:

| seed | compared | refused by the checker | runtime faults agreed | `<if>`s selected | frameless functions | coalesced parameters | mismatches |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 20261214 | 897 | 303 | 0 | 421 | 355 | 660 | 0 |
| 20261215 | 889 | 311 | 41 | 447 | 357 | 654 | 0 |

The refused cases are programs the front end rejects (type mismatch, step
budget); they are counted, not silently skipped. The coverage columns are what
make the run meaningful: the two new lowerings are taken hundreds of times, so
the agreement is not the agreement of code that never ran.

**Existing proofs.** `python3 -m unittest discover -s tests -p 'test_native*.py'`
passes (327 tests, 1 skipped: the QEMU kernel case); `scripts/test_native_linux.py`
and `scripts/test_linux.py` still match the C backend on every example,
including the `65`/`66` fault paths and their stderr markers.

**Regression tests.** `tests/test_native_frameless_return.py` (18 tests) and
`tests/test_native_select.py` (23 tests). The frame file asserts the frameless
prologue/epilogue shape, the coalesced `MOV home, RDI` with no slot store, and
five neighbouring negatives that must keep the slot (a second read, a later
`<let>`, a computed initializer, a `<let>` without a register home, a struct
parameter); execution cases compare against the C backend, including a
coalesced parameter that has to survive an earlier helper call. The select file
asserts one `Jcc` and no `JMP` in the branch loop, both arms still computed,
Ring3/kernel byte-identity, and the negatives that must stay branchy (no
`<else>`, different bindings, a division, a checked array read, a call in an
arm, a compound condition); execution cases prove a zero divisor and an
out-of-range element still fault where the select is refused, and 24 random
condition/arm pairs agree with the select-off lowering. Six deliberately wrong
implementations were injected and each fails at least one test: coalescing a
later `<let>`, dropping the callee-saved save, coalescing the wrong argument
register, swapping the two arms, skipping the else value, and selecting a
faulting arm.

Two existing tests encoded the old behaviour and were updated with it:
`tests/test_native_backend.py` asserted the `PUSH RBP`/`LEAVE` prologue of a
function that now has no frame (it now asserts that shape, and a second test
asserts the framed shape for a function that still needs one), and
`tests/test_benchmark_disasm.py` required the direct kernel to keep at least one
stack operand — which is the number this slice drove to zero.

### 15.4 Not claimed

Not a general register allocator: a value that does not fit the four scalar
homes still gets a slot, and a function that needs one slot keeps the whole
frame it always had. Not a general if-conversion: the select needs the two arms
to be one assignment each to the same scalar, both fault-free; a compound
condition, a call, a division or a checked array read keeps its branch, and the
`compound` kernel still pays for its condition. Nothing here removes a check or
a fault path — the select is refused exactly where one could fire, and both
fault statuses are covered by tests. The parameters of a leaf function are still
spilled when the function needs a slot for anything, and caller-saved registers
are still not used as homes even though a call-free function could use them;
that is the next item this table suggests, and it is not measured here. Ring3
and kernel emission are unchanged by gate, so no browser, kernel or whole-system
claim follows, and every timing above is one shared guest with no frequency
control, one fixed function per row, and no claim of general language
performance.

## 16. N2.12 — caller-saved homes for a call-free function, and destination-directed LEA

Linux only, on top of N2.5–N2.11 (`8be8f33`). No IR, ABI, budget, workflow,
site or LSP change, and no new file: the work is inside
`compiler/native_x86.py`. Both changes sit behind the existing
`_optimize_operands` gate, so every accepted Ring3 `HKEX` image and every
kernel object stays byte-identical.

This slice closes the item §15.4 named as still open — "caller-saved registers
are still not used as homes even though a call-free function could use them" —
and delivers the destination-directed half of PERFORMANCE.md's first "next
round" item, which N2.11 deliberately left out.

### 16.1 Rule

**A function that emits no call keeps its values in caller-saved registers.**
`_call_free_body` accepts a body that contains no `CallIR` anywhere (a language
call also owns R8–R11 as inline argument homes), no `<print>` (a helper call
that returns) and no `<halt>` (a syscall destroys RCX and R11); a node kind the
walk does not know counts as a call, so a wrong analysis refuses the
allocation instead of corrupting a value. The two fault helpers are
deliberately *not* excluded: they are reached only from the fault path, which
ends the process in a `ud2`, so a value they clobber is already unobservable.

The pool is `CALLER_SAVED_HOMES = (R8, R9, R10, R11, RSI, RDI)` — the caller-
saved registers this emitter's own lowering does not use as scratch (RAX, RCX
and RDX are the accumulator, the operand copy and the divide/shift register) —
minus `_call_free_avoid`:

* the argument registers this function's parameters arrive in, because the
  prologue moves them and a home there would be overwritten mid-shuffle;
* R8 when the body holds an `<if>` shaped like the N2.11 select, which parks
  the failing arm in R8 before the taken arm is evaluated;
* RDI when a declaration in the body zeroes a slot block with `REP STOSQ`.

All four analyses take the pool (`_register_locals`, `_array_element_homes`,
`_loop_counter_homes`, `_constant_pool_homes`), so the caller-saved registers
come from the same ranked allocation the callee-saved ones did. The epilogue
saves nothing when the homes are caller-saved, and if the body still needs a
slot it keeps the RBP frame it always had while the homes stay caller-saved.
The two peepholes that needed "a register this frame may hold a value in" now
ask `_Frame.homes()` instead of the ABI class of the register
(`_homed_array_index`, `_emit_scalar_update`): in a call-free frame that
property is what they actually need, and in a calling frame the answer is
unchanged.

**A fully register-resident array reserves no slot block.** `_array_element_homes`
accepts an array only when every access to it is statically proven and literal.
When every element also earns a home, nothing can address the block — the store
path resolves each element to its register — so `_make_frame` no longer
reserves it, which is what lets the `array` fixture lose its frame's 32 bytes.
A partially homed array still reserves its block, because the elements that
kept a slot address it.

**`x*k + c`, `x*k + y` and `a + b` become one `LEA` into the destination.**
`_lea_shape` decides from the IR alone: a product by 2, 3, 5 or 9 is a
base==index address (`[x + x*(k-1)]`), a power-of-two product next to another
term is the SIB index (`[b + x*k]`), two terms are a plain sum, and a literal
term becomes the displacement. `_emit_lea` then emits one instruction with the
*destination* as LEA's result, which is the whole point: the general lowering
leaves the value in RAX, so a store into a register home costs a second copy,
and the `+ 1` of `(v >> 7) ... * 3 + 1` costs a separate `ADD` after the
`LEA`/`IMUL` that made the product. On the running-sum kernels of
`examples/algorithms/` that is six instructions into four.

Accepted only where the substitution is arithmetically identical:

* the expression's own type is 64-bit, so modular `base + index*scale + disp`
  is the language's wrapping `+`/`*` exactly (a 32-bit result would still need
  its normalisation, and this emitter keeps 32-bit values in canonical 64-bit
  form);
* the displacement is a literal whose sign-extended imm32 field is the exact
  64-bit value, the same rule every other immediate follows;
* each operand is either a value that already lives in a register (a register
  home, including a pooled wide literal) or a single non-faulting load, and at
  most one operand may be a computed expression instead (`_select_pure`: no
  call, no fault). The whole shape is resolved before a byte is emitted, so a
  refused shape leaves the stream untouched; the computed operand then goes
  into RAX first and the plain load follows, which is the source order when the
  computed operand is the left one and unobservable when it is not;
* LEA does not set flags. Nothing in this emitter reads flags across an
  expression — every compare re-materialises them where it needs them — so a
  flag-less form is safe here.

The hooks are the value of a `<let>` into a register home, a static-element
store into a register home, the fallback of `_emit_scalar_update` (its chain
planner already had an `x*3 + 1` LEA for the destination form; a chain it
cannot plan now gets the single-shot form), and both arms of the N2.11 select,
which park their values in RDX and R8 directly.

Refusals, each covered by a test: `x + c` stays a plain `ADD`; `x*4 + c` keeps
`IMUL`+`ADD`, which is the same size; `v*6`, `v - 1`, division, shifts and a
non-literal multiplier keep their general lowering; a 32-bit expression, a
displacement outside imm32, and any operand that could fault or call (a
checked array read, a division) emit nothing at all through this path.

### 16.2 Where the bytes went

The eleven fixed compute kernels, exact function bytes this emitter produces,
before (`8be8f33`) and after (`scripts/bench_disasm.py` counting, with
`stack_operands` as that script defines it):

| Workload | instructions | function bytes | stack operands | Jcc |
| --- | ---: | ---: | ---: | ---: |
| mix | 32 → 22 | 113 → 96 | 0 → 0 | 1 → 1 |
| branch | 24 → 15 | 82 → 64 | 0 → 0 | 1 → 1 |
| array | 43 → 31 | 134 → 111 | 6 → 6 | 1 → 1 |
| calls | 34 → 34 | 116 → 116 | 7 → 7 | 1 → 1 |
| compound | 25 → 19 | 106 → 97 | 0 → 0 | 5 → 5 |
| phases | 95 → 73 | 339 → 289 | 0 → 0 | 8 → 8 |
| dead-stores | 21 → 13 | 65 → 50 | 0 → 0 | 1 → 1 |
| loop-constants | 28 → 22 | 95 → 84 | 8 → 8 | 1 → 1 |
| invariant-prefix | 30 → 21 | 90 → 73 | 4 → 4 | 1 → 1 |
| local-cse | 25 → 21 | 79 → 74 | 7 → 7 | 1 → 1 |
| constant-branch | 16 → 10 | 48 → 37 | 0 → 0 | 1 → 1 |

Every kernel that emits no call lost all of its callee-saved `PUSH`/`POP`
pairs: `mix` 5→0 pushes, `branch` 3→0, `compound` 3→0, `phases` 3→0,
`dead-stores` 3→0, `constant-branch` 2→0, and `array` 6→1, `loop-constants`
3→1, `invariant-prefix` 4→1 and `local-cse` 3→1, where the one remaining push
is the `RBP` frame those four still need for a spilled value. `calls` is the
control row and does not change by one byte, because it holds a `CallIR`.
`array` keeps a frame — its parameter is spilled once the four hot elements and
the counter own the pool — but its two reloads of that parameter are unchanged
and two of its four element stores are now a single LEA.

The fourteen whole programs in `examples/algorithms/` (identical sources, one
session): `.text` **17,263 → 17,195 bytes (−0.4 %)**, six shrank
(`xoshiro256` −26, `monte-carlo-pi` −16, `rule30` −12, `crc32` −9,
`bitset-sieve` −5; `fibonacci`, `sort-search`, `rle-roundtrip`, `tiny-cpu`,
`graph-bfs`, `min-heap`, `hash-table`, `ring-buffer` and `memory-pool`
unchanged, as every one of them keeps a slot in its hot function). Every
program's stdout still matched its independent Python oracle on every build,
warm-up and timed launch.

### 16.3 Evidence

**Paired same-process A/B, and which half of the change moved what.** Three
arms of one kernel in one process, 15 ABBA blocks of 50,000 calls each, every
block's checksum checked against the Python oracle, `taskset` on one core:
**B** is the module at `8be8f33`, **H** is this working tree with the LEA pass
patched off, **A** is this working tree.

| Workload | B (ms) | H (ms) | A (ms) | H/B | A/H | A/B | bytes B/H/A |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| mix | 11.881 | 11.709 | 11.605 | 0.986 | 0.991 | 0.977 | 113/96/96 |
| branch | 3.013 | 3.032 | 2.689 | 1.006 | **0.887** | **0.893** | 82/73/64 |
| array | 4.654 | 4.652 | 4.564 | 1.000 | **0.981** | **0.981** | 134/116/111 |
| calls | 3.604 | 3.572 | 3.588 | 0.991 | 1.004 | 0.996 | 116/116/116 |
| compound | 8.776 | 8.238 | 8.562 | 0.939 | 1.039 | 0.976 | 106/97/97 |
| phases | 3.515 | 3.520 | 3.543 | 1.001 | 1.007 | 1.008 | 339/337/289 |
| dead-stores | 3.584 | 3.585 | 3.590 | 1.000 | 1.002 | 1.002 | 65/56/50 |
| loop-constants | 3.634 | 3.676 | 3.582 | 1.011 | 0.975 | 0.986 | 95/90/84 |
| invariant-prefix | 2.696 | 2.705 | 2.712 | 1.003 | 1.003 | 1.006 | 90/81/73 |
| local-cse | 4.659 | 4.640 | 4.683 | 0.996 | 1.009 | 1.005 | 79/74/74 |
| constant-branch | 3.682 | 3.688 | 3.706 | 1.002 | 1.005 | 1.007 | 48/43/37 |

`mix` and `compound` emit the *same bytes* in H and A (the LEA pass has nothing
to fuse there), so their A/H column is this host's noise floor with the arms
interleaved, measured rather than assumed: **0.991 and 1.039, about ±4 %**. That
is the test every other row has to clear, and only `branch` clears it — its
gain is entirely the LEA pass (H/B 1.006, A/H 0.887), 89 instructions and
1.5 ns per call inside a 64-iteration loop whose body went from 11 instructions
to 9 — and `array` sits right at the edge (A/H 0.981, again all from LEA).

A separate two-pass A/B with only two arms (before vs this tree, same 15 blocks,
same checks): `branch` 0.9105 and 0.9074, `array` 0.9719 and 0.9772, `compound`
0.9588 and 0.9779, and every other kernel between 0.985 and 1.018 — that is,
inside the noise the identical-byte arms show. **The caller-saved homes are a
code-size and instruction-count change; on these kernels they are not a speed
change**, including on `compound`, whose 9 bytes are entirely push/pop and
whose 0.94/0.96/0.98 readings therefore cannot be attributed. `branch` is the
one kernel where the removed `ADD` and copy sat inside the loop-carried
dependency chain, and its −10 % is the one real speed effect of this slice.

**Direct against GCC, G++ and Rust on this host.** 50,000 calls × 64 rounds, 16
trials, order alternating forward/reversed, `gcc`/`g++` 14.2.0 `-O2`, `rustc`
1.100.1 `-C opt-level=2`, CPU 2, median of three independent passes, each pass
a median of 16 interleaved trials:

| Workload | direct | gcc | g++ | rustc | direct/gcc | direct/g++ | direct/rustc |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| mix | 11.988 | 12.023 | 12.093 | 12.003 | 0.997 | 0.991 | 0.999 |
| branch | 2.738 | 6.915 | 6.893 | 7.299 | **0.396** | **0.397** | **0.375** |
| array | 4.922 | 4.777 | 4.797 | 4.770 | 1.030 | 1.026 | 1.032 |
| calls | 3.793 | 3.785 | 3.752 | 3.739 | 1.002 | 1.011 | 1.014 |
| compound | 9.506 | 8.817 | 8.718 | 9.370 | 1.078 | 1.090 | 1.015 |
| phases | 3.868 | 3.863 | 3.880 | 3.907 | 1.001 | 0.997 | 0.990 |
| dead-stores | 3.722 | 3.733 | 3.750 | 3.760 | 0.997 | 0.993 | 0.990 |
| loop-constants | 3.913 | 3.854 | 3.876 | 3.860 | 1.015 | 1.009 | 1.014 |
| invariant-prefix | 2.961 | 2.952 | 2.983 | 2.982 | 1.003 | 0.993 | 0.993 |
| local-cse | 4.812 | 4.836 | 4.808 | 4.125 | 0.995 | 1.001 | 1.167 |
| constant-branch | 3.753 | 3.756 | 3.790 | 3.773 | 0.999 | 0.990 | 0.995 |

Absolute times move between sessions on this shared guest (the same kernel
measured 4.57–5.23 ms across three passes of the array work), but the
within-session ratios reproduced to ±1 % across those passes (`array`
1.018–1.030 against GCC, `compound` 1.075–1.081, `branch` 0.394–0.397). Eight
of eleven kernels are within 1.6 % of GCC; `branch` is 2.5× faster because it
has no data-dependent jump at all; `compound` keeps its five conditional
branches (the N2.11 select deliberately does not take a compound condition) and
pays 7.5–8 % for them; `array` is 1.8–3 % behind while carrying a runtime index
path the compiler folds away. Instruction counts after this slice, direct
against GCC: `mix` 22 vs 23, `branch` 15 vs 17, `compound` 19 vs 19,
`constant-branch` 10 vs 12, `dead-stores` 13 vs 12, `phases` 73 vs 68,
`array` 31 vs 16, `loop-constants` 22 vs 12, `invariant-prefix` 21 vs 14,
`local-cse` 21 vs 13, `calls` 34 vs 13.

**Differential fuzz against the unchanged C backend.**
`scripts/test_native_fuzz.py` generates bounded random programs (`u64`/`u32`/
`i32` locals, `+ - * / % ^ & | << >>`, `and`/`or`/`not` conditions, `<repeat>`,
`<for>`, `<while>`, `<if>`/`<else>` including the select shape, single-return
functions with 0–2 parameters, guarded and unguarded divisions), compiles each
one with this backend and with the C backend plus `gcc -O2`, and requires the
same stdout, stderr and exit status. The run now also counts the two N2.12
lowerings, so it cannot pass by never reaching them. Two seeds of 1,200 cases:

| seed | compared | refused by the checker | runtime faults agreed | address forms fused | call-free functions with caller-saved homes | select | frameless functions | mismatches |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 20261214 | 857 | 343 | 37 | 628 | 662 | 396 | 337 | 0 |
| 20261215 | 889 | 311 | 41 | 668 | 678 | 447 | 357 | 0 |

The refused cases are programs the front end rejects (type mismatch, step
budget); they are counted, not silently skipped.

**Existing proofs.** `python3 -m unittest discover -s tests -p 'test_native*.py'`
passes (365 tests, 1 skipped: the QEMU kernel case — 330 of them from N2.5–N2.11
plus the 35 new ones); `scripts/test_native_linux.py` and
`scripts/test_linux.py` still match the C backend on every example, including
the `65`/`66` fault paths and their stderr markers.

**Regression tests.** `tests/test_native_caller_saved_lea.py` (35 tests): which
bodies qualify and which do not (a call, a nested call in a branch, a
declaration, a select body), the exact pool after the avoid set, the
call-free frame (no stored register, no slot, no `PUSH`/`LEAVE`) against the
same body under the old callee-saved allocation, the fully homed array with no
slot block and its partially homed neighbour that keeps one, `_lea_shape`
accepting 2/3/5/9, the index scales and the sum, and refusing `x + c`, `x*4 + c`,
`v*6`, `v - 1`, `v*4 + 1`, `(v + x) + 1`, a non-literal multiplier; `_emit_lea`
emitting exactly one LEA into the destination home and emitting *nothing at
all* for a 32-bit type, an out-of-range displacement, a plain add and a
faulting operand; and execution against the C backend at the wrapping and
signed edges.

Four deliberately wrong variants were injected and each changes the answer or
fails a test: homes in R8 in a select body (the parked arm overwrites the
value), homes in RDI when a declaration zeroes a slot block (`REP STOSQ` reads
RDI), a wrong self scale (`3` mapped to scale 4), and a wrong index scale
(`2` mapped to scale 4). Two existing tests that encoded the old allocation were
updated with it: `tests/test_native_backend.py`'s prologue test now builds a
*calling* function for the push/pop encoding and a call-free one for the empty
prologue, and its corpus-size gate holds N2.12's LEA forms off on both sides so
it still measures the N2.8 pass alone; `tests/test_native_frameless_return.py`
rebuilds its frames with the same `call_free` flag the emitter used and its
saved-register defect injection now uses a function that calls.

### 16.4 Not claimed

Not a general register allocator, and not a general if-conversion: a value that
does not fit the pool still gets a slot, a caller-saved home is only ever given
to a body with no call in it, and a body with one call keeps every byte of its
N2.5 allocation. Not a general LEA-isel: only the five shapes above, only at
64-bit type, only with a literal displacement, and only when every operand is
already in a register or is one non-faulting load. Nothing here removes a check
or a fault path — the address forms are refused exactly where an operand could
fault, and both fault statuses are covered by tests.

The speed claim is `branch` alone: on the other ten kernels the size reduction
did not survive measurement, and on this host an effect has to clear about ±4 %
before it means anything. Every timing above is one shared guest with no
frequency control, one fixed function per row, and no claim of general language
performance. Ring3 and kernel emission are unchanged by gate, so no browser,
kernel or whole-system claim follows either.

## 17. N2.13 — a branchless boolean tree, and shift-and-xor into the destination

Linux only, on top of N2.5–N2.12 (`5e536dd`). No IR, ABI, budget, workflow,
site or LSP change, and no new file: the work is inside
`compiler/native_x86.py`. Both lowerings sit behind the existing
`_optimize_operands` gate, so every accepted Ring3 `HKEX` image and every
kernel object stays byte-identical.

This slice takes the first two items §16 left open — "`compound` keeps its five
conditional branches" and "`array` still copies each element value through
RAX" — and closes the `compound` row with the one measured double-digit gain
left in the fixed comparison.

### 17.1 Rule

**An `and`/`or`/`not` tree over pure comparisons becomes bytes, not branches.**
N2.11 lowered a *single* comparison to `CMOV`; a compound condition fell back to
the general path and kept one data-dependent jump per leaf. Now
`_bool_bit_registers` measures the tree from its shape alone — a leaf comparison
needs one byte register, a negation needs what its operand needs, and an
`and`/`or` node needs one more than its widest operand *after the first*, because
the first operand accumulates straight into the result byte and each later one
is materialised in its own byte and folded in with a single `AND`/`OR`.
`_test_plan` turns that into a decision before either arm is emitted:

* `("flags", ())` — the N2.11 single comparison, already one `CMP`/`TEST` with
  its result in the flags, unchanged;
* `("bits", registers)` — the tree: every leaf is one `TEST`/`CMP` plus
  `SETcc r8`, the tree is folded with byte `AND`/`OR` (and `XOR r8, 1` for a
  negation), and one `TEST r8, r8` at the end puts the result back in the flags
  for the same single `CMOV` the single-comparison path already used;
* `None` — not a candidate: some leaf is not a pure comparison, or no byte
  register is spare.

The leaves are admitted by `_select_pure`, which is what makes evaluating *all*
of them correct rather than merely faster: nothing in the tree can fault, call,
or read a bounds-checked element, so the language's short-circuit `and`/`or` is
a value-level property that a 0/1 `AND`/`OR` reproduces exactly. A tree with one
impure leaf is refused whole and keeps the branchy lowering, byte for byte as
before.

**A condition never uses a register the frame holds a value in.** `_select_scratch`
picks from the fixed order `SELECT_BYTE_SCRATCH = (R9, R10, R11, RSI, RDI, RBX,
R12, R13, R14, R15)` after dropping every register in `_Frame.homes()` and the
four the select path itself reserves: RAX and RCX (which a pure operand's own
lowering writes freely) and RDX and R8 (which park the two arm values). The
order is fixed and the frame is the only input, so the same source always
compiles to the same bytes. If fewer spare registers remain than the tree needs,
`_select_plan` returns `None` and the statement keeps its branches — the
fallback is decided before a byte is emitted, so the arms cannot be half
computed.

**`X ^ (Y >> k)` is computed in the register that holds the result.**
`_emit_shift_xor` emits `MOV dst, Y` / `SHR dst, k` / `XOR dst, X`, which is the
exact three instructions GCC picks for `a[i] = a[j] ^ (a[k] >> n)`; the general
lowering shifts in RAX and then copies into the destination, and the copy into
the destination is the whole overhead. `_emit_destination_form` therefore tries
the N2.12 address form and then this one, and the four call sites that already
named their destination (a `<let>`'s home, a `<set>`'s home, a static element's
home, and each parked select arm) gained it without a new analysis.

Accepted only where the substitution is exact:

* the expression is `XOR` at 64-bit type, so modular `^` needs no width
  normalisation;
* one side is `SHR` by a literal `1..63` (`0` and `>= 64` are the identity and
  the language's overshift-to-zero, which the general path owns) at 64-bit type;
* both operands are single loads — a literal, a scalar local, or a statically
  proven element — so neither can fault or call, and either can be named by an
  instruction instead of materialised in RAX;
* the destination does not already hold `X`, because `X` is read *after* the
  shift, so the shift has to be the copy of `Y` for the form to be exact.

Nothing here drops a check or a fault path: the shapes are refused exactly
where an operand could fault, and both fault statuses stay on the general path.

### 17.2 Where the bytes went

The eleven fixed compute kernels, exact function bytes this emitter produces,
before (`5e536dd`) and after (`scripts/bench_disasm.py` counting, with
`stack_operands` as that script defines it):

| Workload | instructions | function bytes | stack operands | Jcc |
| --- | ---: | ---: | ---: | ---: |
| mix | 22 → 22 | 96 → 96 | 0 → 0 | 1 → 1 |
| branch | 15 → 14 | 64 → 61 | 0 → 0 | 1 → 1 |
| array | 31 → 29 | 111 → 105 | 6 → 6 | 1 → 1 |
| calls | 34 → 34 | 116 → 116 | 7 → 7 | 1 → 1 |
| compound | **19 → 22** | 97 → 96 | 0 → 0 | **5 → 1** |
| phases | 73 → 73 | 289 → 289 | 0 → 0 | 8 → 8 |
| dead-stores | 13 → 12 | 50 → 47 | 0 → 0 | 1 → 1 |
| loop-constants | 22 → 22 | 84 → 84 | 8 → 8 | 1 → 1 |
| invariant-prefix | 21 → 21 | 73 → 73 | 4 → 4 | 1 → 1 |
| local-cse | 21 → 21 | 74 → 74 | 7 → 7 | 1 → 1 |
| constant-branch | 10 → 10 | 37 → 37 | 0 → 0 | 1 → 1 |

`calls` keeps its 7 conditional branches because its loop body calls, so its
frames are not call-free and nothing in this slice applies; that row is the
control. `compound` is the only kernel that gains instructions, and it is also
the only one that loses branches — 22 instructions with one `Jcc` against 19 with
five is the trade this slice is: on a data-dependent condition the jump costs
far more than the four extra ALU instructions. `array` and `branch` lose two and
one instruction respectively with no branch count change, entirely from the
destination form; `dead-stores` loses one. The other seven are byte-identical.

The fourteen whole programs in `examples/algorithms/` (identical sources, one
session): `.text` **17,195 → 17,195 bytes**, unchanged — none of them carries a
compound-condition select or a static `X ^ (Y >> k)` element update, so this
slice is visible only where those shapes occur.

### 17.3 Evidence

**Paired same-process A/B.** Both arms are built from the *same* driver and the
exact bytes this compiler emits — one from the module at `5e536dd`, one from the
working tree — then timed alternately inside one process, 15 ABBA blocks of
50,000 calls per arm, every block's checksum checked against the Python oracle,
`taskset` on CPU 2:

| Workload | before (ms) | after (ms) | ratio | bytes | attributable |
| --- | ---: | ---: | ---: | --- | --- |
| compound | 9.300 | 6.567 | **0.706** | 97 → 96 | yes, all of it |
| array | 4.770 | 4.714 | 0.988 | 111 → 105 | at the edge |
| dead-stores | 3.662 | 3.655 | 0.998 | 50 → 47 | no (inside the band) |
| calls | 3.722 | 3.703 | 0.995 | 116 → 116 | noise control |
| mix | 11.705 | 11.779 | 1.006 | 96 → 96 | noise control |
| phases | 3.661 | 3.712 | 1.014 | 289 → 289 | noise control |
| loop-constants | 3.664 | 3.665 | 1.000 | 84 → 84 | noise control |
| invariant-prefix | 2.765 | 2.756 | 0.997 | 73 → 73 | noise control |
| local-cse | 4.590 | 4.690 | 1.022 | 74 → 74 | noise control |
| constant-branch | 3.766 | 3.762 | 0.999 | 37 → 37 | noise control |
| branch | 2.634 | 2.640 | 1.003 | 64 → 61 | no (inside the band) |

The seven rows whose bytes do not change measure between 0.995 and 1.022 with
the arms interleaved, so that is this session's noise floor, and `compound`'s
0.706 clears it by an order of magnitude. `array`'s 0.988 is at the edge and is
recorded as such; `branch`'s three bytes are a size change with no time change.

**Why the branchless arm wins inside the measurement, not just in theory.**
`branch` already showed the size of the effect for one data-dependent jump
(N2.11: 1.115× GCC → 0.396×). `compound` has three such jumps per iteration and
paid 7.5–8 % for them. A hand-written probe of the exact branchless sequence this
slice now emits measured 0.615× the previous emitted function *before* the
compiler change existed, which is what the 0.706 pairing then delivered with the
compiler's own register choices (RDX/R8 parked arms, R11/RSI or similar as the
condition bytes) and its extra arm copy.

**Direct against GCC, G++ and Rust on this host.** 50,000 calls × 64 rounds, 16
trials, order alternating forward/reversed, `gcc`/`g++` 14.2.0 `-O2`, `rustc`
1.100.1 `-C opt-level=2`, CPU 2, median of three independent passes, each pass a
median of 16 interleaved trials:

| Workload | direct | gcc | g++ | rustc | direct/gcc | direct/g++ | direct/rustc | N2.12 direct/gcc |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| mix | 12.287 | 12.158 | 12.264 | 12.351 | 1.011 | 1.002 | 0.995 | 0.997 |
| branch | 2.804 | 7.007 | 7.044 | 7.346 | **0.400** | **0.398** | **0.382** | 0.396 |
| array | 4.680 | 4.644 | 4.633 | 4.651 | 1.008 | 1.010 | 1.006 | 1.030 |
| calls | 3.849 | 3.817 | 3.813 | 3.863 | 1.008 | 1.010 | 0.996 | 1.002 |
| compound | 6.946 | 8.801 | 8.851 | 9.321 | **0.789** | **0.785** | **0.745** | 1.078 |
| phases | 3.813 | 3.777 | 3.780 | 3.799 | 1.009 | 1.009 | 1.003 | 1.001 |
| dead-stores | 3.834 | 3.819 | 3.818 | 3.837 | 1.004 | 1.004 | 0.999 | 0.997 |
| loop-constants | 3.736 | 3.702 | 3.693 | 3.719 | 1.009 | 1.012 | 1.005 | 1.015 |
| invariant-prefix | 2.773 | 2.768 | 2.791 | 2.814 | 1.002 | 0.994 | 0.986 | 1.003 |
| local-cse | 4.744 | 4.774 | 4.735 | 4.023 | 0.994 | 1.002 | 1.179 | 0.995 |
| constant-branch | 3.781 | 3.775 | 3.776 | 3.778 | 1.001 | 1.001 | 1.001 | 0.999 |

`compound` is the row this slice was aimed at, and it moved from 1.078× GCC to
**0.789×** — from 7.8 % behind GCC to 21 % ahead of it, and 25 % ahead of Rust —
because it now emits no data-dependent jump at all while GCC still emits three.
`array` moved from 1.030× to 1.008×. Ten of eleven rows are within 1.2 % of GCC;
the remaining gaps are `array`'s 0.8 % and the noise-level 0.4–1.1 % spreads on
the byte-identical rows.

### 17.4 `local-cse` (1.167× Rust) — what it actually is

The last row with a visible gap is `local-cse` at 1.179× Rust and 0.994× GCC:
our emitted loop and GCC's are equally fast, and Rust is 15–18 % faster than both.
Five hand-written variants of the same kernel, timed in the same harness with the
same driver, say why:

| arm | shape | ratio to the emitted function |
| --- | --- | ---: |
| `nocopy` | the emitted loop with the redundant copy of the CSE'd `<let>` removed | 0.998 |
| `inreg` | GCC's own shape: no memory round trip, `3x` then `6x+1` | 0.993 |
| `unroll2` | the emitted loop unrolled twice | 0.996 |
| `unroll4` | GCC's shape unrolled four times | 1.000 |
| `rustc` | Rust's own emission | **0.844** |

So neither the store/reload pair nor unrolling is the gap: removing either
changes nothing measurable. What Rust does differently is the loop-carried
value itself — it rotates the recurrence to carry `d = v ^ (v >> 7)`, doubles
with a one-cycle `ADD`, and uses the evenness of `6d` to keep the `+1` off the
shift's operand, so its loop-carried path is one cycle shorter than the two
scaled `LEA`s (`base + index*scale`, two cycles each on this core) that both GCC
and this backend emit. That is an instruction-selection artefact of Rust's
backend on a deliberately folded kernel, not a property of either language, and
the honest result is the one stated in [PERFORMANCE.md](PERFORMANCE.md)'s
N2.13 section: this backend is level with GCC here and does not chase Rust's
rotation.

### 17.5 Not claimed

Not a general if-conversion: only an `and`/`or`/`not` tree whose leaves are all
pure comparisons, only when both arms are one assignment to the same scalar, and
only when enough byte registers are spare. Not a general boolean optimiser: the
tree is emitted in source order, leaf by leaf, with no constant folding inside
it, no common-subexpression reuse between leaves, and no attempt to pick a
shorter predicate than the one written. Not a general two-address isel: the
destination form covers `LEA` shapes and `X ^ (Y >> k)` with single-load
operands, and everything else keeps the general lowering.

The speed claim is `compound` (0.706 paired, 0.789× GCC) and, at the edge of
measurement, `array` (0.988 paired, 1.008× GCC). The other nine kernels are
unchanged or inside this session's ±2 % band. Every timing above is one shared
guest with no frequency control, one fixed function per row, and no claim of
general language performance. Ring3 and kernel emission are unchanged by gate,
so no browser, kernel or whole-system claim follows either.

## 18. N2.14 — compact immediates and rel8 branches (2026-12-15)

Linux only, on top of N2.5–N2.13 (`fca8054`). No IR, ABI, budget, workflow,
site or LSP change, and no new file: the work is inside
`compiler/native_x86.py`. All three encodings sit behind the existing
`_optimize_operands` gate, so every accepted Ring3 `HKEX` image and every
kernel object keep byte-identical output; the new assembler flags
(`compact_immediates`, `relax_branches`) default to off, which is what the
Ring3 and kernel paths use.

This slice was chosen by measurement, not by intuition. After N2.13 the fixed
kernels have **no measurable time headroom left**: ten of the eleven rows sit
within 1.2 % of `gcc -O2`, `branch` and `compound` are 2.5× and 1.27× *faster*
than GCC, and the only remaining gap (`local-cse`, 1.17× Rust, 0.99× GCC) was
already answered in §17.4 as Rust's own rotated recurrence rather than a shape
this emitter can copy. What is left is **size**, which
[PERFORMANCE.md](PERFORMANCE.md) tracks separately because a kernel's image
size is a product constraint, not a comfort: the fourteen fixed programs
emit 17,195 bytes of `.text` against GCC's 15,979 and G++'s 9,918.

A byte-budget pass over those 17,195 bytes said where they go:

| encoding class | instructions | bytes | share |
| --- | ---: | ---: | ---: |
| memory operand with disp32 | 441 | 3,087 | 18.2 % |
| `REX.W C7 /0` move of a value below 2³² | 274 | 1,918 | 11.3 % |
| `JMP`/`Jcc` with a 3–4 byte displacement | 387 | 2,205 | 12.8 % |
| `81 /digit` ALU with an imm32 below 128 | 155 | 1,085 | 6.3 % |

Three of those four columns are the same mistake — carrying a 32-bit field for
a value that fits in eight bits, or for a value whose upper half the
architecture already defines. The disp32 row is not: those accesses sit beyond
the −128…127 window of a frame that holds 64-element arrays, so they are the
addressing form the program actually needs (N2.5's compact frame already takes
the disp8 form wherever it is exact).

### 18.1 Rule

**1. A non-negative 64-bit immediate below 2³² moves through the 32-bit form.**
`MOV r32, imm32` (`B8+rd`) writes its register's upper 32 bits as zero by
architectural definition, so it produces the same 64-bit value as
`REX.W C7 /0` in five bytes instead of seven (six against seven for R8–R15).
Accepted only for `0 <= value < 2³²`: a negative value needs `C7`'s sign
extension and an immediate of 2³² or more needs `MOVABS`, and both keep the
form they had.

**2. `CMP` and `ADD` take the sign-extended imm8 form when it is exact.**
Group 1's `83 /digit` encodes an immediate of −128…127 in one byte instead of
four, with identical semantics because it is sign-extended exactly like the
`81 /digit` imm32 form. This covers a register operand (`cmp_ri32`,
`add_ri32`) and a frame operand (`mem_cmp_imm`), which is where the bounds
checks against an array length and the small step of an index expression live.
The `add_ri32` zero case still emits nothing at all.

**3. A `JMP`/`Jcc` becomes rel8 when it reaches.** Every branch is emitted in
its long form and recorded; `_CodeGen.run()` calls `relax_branches()` once,
after the whole body (entry, functions and helpers) exists, and only then is the
image laid out, so the data offset and the ELF program headers are computed on
the shrunk code. `JMP rel8` is two bytes against five and `Jcc rel8` two against
six; `CALL` has no rel8 form and is untouched.

The relaxation decision is a monotone fixpoint rather than a guess:

* a branch is decided by the displacement it would have **in its own short
  form**, computed on the layout with that shrink already applied. A forward
  target moves with the branch's own shrink and a backward one does not, and
  building the trial layout is what keeps both cases exact instead of
  double-counting one of them;
* shrinking any branch can only bring every *other* branch closer — a forward
  target and the branch end both move earlier by the same amount, and for a
  backward branch the end moves toward its target — so a branch that has been
  shrunk cannot fall out of range later, and the loop terminates;
* a branch outside −128…127 after all shrinks keeps its long form, its `rel32`
  fixup and its exact previous bytes; labels, fixups and linker relocations are
  remapped to the new offsets, and a shrunk branch drops the fixup it
  contributed and carries its own one-byte displacement;
* `relax_branches()` is idempotent and refuses any further branch emission, so
  a half-relaxed body cannot be assembled by accident.

Nothing here changes a check, an evaluation order, a register assignment or a
fault path. Every decision is made from the emitted layout alone, and a shape
that does not fit its exact range keeps the bytes it had.

### 18.2 Where the bytes went

The eleven fixed compute kernels, exact function bytes
(`scripts/bench_disasm.py`), before (`fca8054`) and after:

| Workload | instructions | function bytes | Jcc | jmp |
| --- | ---: | ---: | ---: | ---: |
| mix | 22 → 22 | 96 → 92 | 1 → 1 | 0 → 0 |
| branch | 14 → 14 | 61 → 57 | 1 → 1 | 0 → 0 |
| array | 29 → 29 | 105 → 98 | 1 → 1 | 0 → 0 |
| calls | 34 → 34 | 116 → 109 | 1 → 1 | 0 → 0 |
| compound | 22 → 22 | 96 → 92 | 1 → 1 | 0 → 0 |
| phases | 73 → 73 | 289 → 257 | 8 → 8 | 0 → 0 |
| dead-stores | 12 → 12 | 47 → 41 | 1 → 1 | 0 → 0 |
| loop-constants | 22 → 22 | 84 → 75 | 1 → 1 | 0 → 0 |
| invariant-prefix | 21 → 21 | 73 → 66 | 1 → 1 | 0 → 0 |
| local-cse | 21 → 21 | 74 → 67 | 1 → 1 | 0 → 0 |
| constant-branch | 10 → 10 | 37 → 33 | 1 → 1 | 0 → 0 |

No kernel changes its instruction count or its branch count: every row is the
same code in shorter fields, and the four to thirty-two bytes per function are
the immediates and the loop edge. Across the eleven rows: **1,078 → 987 bytes
(−8.4 %)**.

The fourteen whole programs in `examples/algorithms/`, `.text` bytes measured
from the image itself:

| Program | before | after | change | `gcc -O2` | `g++ -O2` |
| --- | ---: | ---: | ---: | ---: | ---: |
| fibonacci | 586 | 490 | −16.4 % | 842 | 409 |
| rule30 | 1,759 | 1,574 | −10.5 % | 1,737 | 1,001 |
| xoshiro256 | 2,434 | 2,263 | −7.0 % | 2,506 | 1,033 |
| monte-carlo-pi | 1,325 | 1,215 | −8.3 % | 1,195 | 537 |
| crc32 | 461 | 395 | −14.3 % | 664 | 393 |
| sort-search | 1,062 | 905 | −14.8 % | 883 | 617 |
| bitset-sieve | 794 | 666 | −16.1 % | 819 | 553 |
| rle-roundtrip | 1,138 | 957 | −15.9 % | 1,011 | 761 |
| tiny-cpu | 1,827 | 1,533 | −16.1 % | 1,267 | 857 |
| graph-bfs | 966 | 818 | −15.3 % | 947 | 617 |
| min-heap | 1,178 | 1,021 | −13.3 % | 819 | 633 |
| hash-table | 1,300 | 1,125 | −13.5 % | 1,075 | 809 |
| ring-buffer | 891 | 755 | −15.3 % | 883 | 665 |
| memory-pool | 1,474 | 1,333 | −9.6 % | 1,331 | 1,033 |
| **total** | **17,195** | **15,050** | **−12.5 %** | **15,979** | **9,918** |

Every program shrank, the smallest by 7.0 % and the largest by 16.4 %, and the
whole-file artifacts went 22,857 → 20,705 bytes (−9.4 %). For the first time
the direct backend's whole-corpus `.text` is **smaller than `gcc -O2`'s**
(15,050 against 15,979, 0.94×) while still being 1.52× G++'s — G++ remains the
smallest emitter on this corpus and nothing here chases it.

### 18.3 Evidence

**Correctness.** Every accepted change is checked at four levels, cheapest
first:

* **Encoder bytes** (23 new cases in
  [tests/test_native_branch_relaxation.py](../tests/test_native_branch_relaxation.py)):
  the exact bytes of both forms, both ends of every range (−128/127 inside,
  −129/128 outside), the `MOV` zero-extension boundary (0, 0xFFFFFFFF inside;
  −1, −2³¹, 2³² outside), and the same encoders with the flags off, which must
  reproduce the old bytes exactly.
* **Relaxation structure**: a jump at exactly 127 payload bytes shrinks
  (`EB 7F`) and one at 128 stays long with its real displacement; a branch whose
  *long* form is out of range (130 bytes) still shrinks because its short form
  reaches; a backward branch at −128 shrinks and at −129 keeps the long form;
  labels and `call` fixups resolve to the same targets after the body moves; a
  branch after relaxation is refused; the same source compiles to the same bytes
  twice.
* **Whole fixtures**: every one of the 427 branches in the 25 fixed fixtures
  (14 corpus programs and 11 kernels, entry code included) is decoded from the
  emitted bytes and its target must be a bound label; 342 of them are in the
  rel8 form and the other 85 keep the long one.
* **Execution**: the eleven kernels are validated against their independent
  Python oracle on every one of the 16 trials × 4 backends × 3 passes below, the
  corpus benchmark re-validates all 14 programs against their oracle on every
  build, warm-up and timed launch (56 program/backend pairs), a checked array
  read still exits 66 with `HTMLK_ARRAY_BOUNDS`, and the differential fuzz
  (`scripts/test_native_fuzz.py`) compared **1,746** generated programs against
  the unchanged C backend over two seeds with no mismatch. The full native suite
  is 427 tests, all passing; the full repository suite has the same 521
  environment-only failures with and without this change on this host (missing
  `libubsan.so.1` and no system compiler image), so nothing here is hidden by a
  green run.

**Timing.** None, and it is worth being blunt about it: this slice removes
bytes, not work. The same eleven kernels, 50,000 calls × 64 rounds, 16 trials,
order alternating forward/reversed, `taskset` on CPU 2, three independent
passes, median of the three per-pass medians, all four backends on the same host
in the same session:

| Workload | before (ms) | after (ms) | direct/gcc before | direct/gcc after |
| --- | ---: | ---: | ---: | ---: |
| mix | 11.339 | 11.370 | 0.999 | 0.999 |
| branch | 2.626 | 2.651 | 0.397 | 0.398 |
| array | 4.442 | 4.453 | 1.004 | 1.009 |
| calls | 3.552 | 3.531 | 1.001 | 1.005 |
| compound | 6.310 | 6.282 | 0.784 | 0.785 |
| phases | 3.593 | 3.528 | 1.005 | 1.003 |
| dead-stores | 3.535 | 3.556 | 1.002 | 1.004 |
| loop-constants | 3.557 | 3.546 | 0.996 | 1.000 |
| invariant-prefix | 2.668 | 2.666 | 0.996 | 1.001 |
| local-cse | 4.385 | 4.413 | 0.998 | 1.009 |
| constant-branch | 3.516 | 3.520 | 1.003 | 0.999 |

Every row moved by less than 1.2 % and every ratio by at most 0.011, i.e. inside
this host's run-to-run band; nothing here is reported as a speed change, in
either direction. The whole-program launch medians are likewise unchanged inside
a band this shared host cannot narrow: on this session they were bimodal
(0.28–0.33 ms or 1.3–1.4 ms for a 1 KB static ELF, depending on which scheduler
gap the launch landed in), so they are quoted as noise, not as a result.

### 18.4 Not claimed

Not a speed improvement, and not a general encoder optimiser. The imm8 forms
are limited to group 1 (`CMP`/`ADD`; `TEST` has no imm8 form for a 64-bit
register and a `MOV` store of a qword has none either, so both keep imm32), the
32-bit `MOV` form is limited to values the architecture zero-extends correctly,
and relaxation is limited to `JMP`/`Jcc` whose final layout fits rel8 — 302 of
the 387 corpus branches do, the other 85 keep the long form and their exact
previous bytes. Nothing is applied to the Ring3 `HKEX` image or the kernel
object; adopting either there is a separate slice with its own byte and size
budget evidence, because those images have their own caps
(`HKE_MAX_CODE_BYTES`, `KERNEL_TEXT_MAX_BYTES`) and their own validated byte
layout.

The size claim is the per-program table above: −7.0 % to −16.4 %, −12.5 % over
the corpus, −8.4 % over the eleven kernel functions, and whole-corpus `.text`
now below `gcc -O2`'s. It is a property of these fixed 14 programs and 11
kernels with this emitter and these flags; it is not a general statement about
program size, and the comparison with GCC and G++ is same-host, same-session,
same-fixtures only.

## 19. N2.15 — frame layout by size class (2026-12-17)

Linux only, on top of N2.5–N2.14 (`a3c8978`). No IR, ABI, budget, workflow, site
or LSP change, and no new lowering: the work is inside `compiler/native_x86.py`
(`_make_frame`) behind the existing `_optimize_operands` gate, so every accepted
Ring3 `HKEX` image and every kernel object keep byte-identical output.

This slice was chosen the same way N2.14 was: by measuring the emitted bytes.
N2.13 left the eleven fixed kernels with no measurable time headroom, N2.14 took
the fourteen-program corpus from 17,195 to 15,050 bytes of `.text`, and a
displacement census over those 15,050 bytes said that the largest remaining
class was not an instruction at all — it was the **four-byte displacement**:
404 scalar and small-array accesses carried a `disp32` where the one-byte form
was all the offset needed (2,807 bytes, 18.7 % of the corpus `.text`).

The cause was source order. `_make_frame` reserved one block per binding and per
bounded loop as it walked the statements, so the first declared value sat
nearest `rbp` and the last — or any value declared after a 64-element array —
ended up hundreds of bytes below it. A frame that holds one 512-byte array puts
every later scalar out of the ±127 window even though there is nothing in the
window but that array's own body.

### 19.1 Rule

**Blocks are the same; only their offsets change.** `_make_frame` still reserves
one block per binding (parameter, local, array, struct), one per `RepeatIR`
index and one per bounded loop's hidden counter, with the same sizes, the same
zeroing, the same scratch and struct-return blocks and the same total frame size.
With `compact_layout` on — the Linux emitter, which is where `_optimize_operands`
already selects every other N2 pass — the blocks are collected in source order
and their displacements are then assigned **smallest block first**, nearest
`rbp`:

* a block of *n* words adds 8*n* bytes to the reserved frame, exactly as before,
  so no value moves relative to another value inside its own block (array
  elements and struct fields keep their internal order and their 8-byte stride);
* stable sorting keeps source order between blocks of the same size, so a frame
  of one-word blocks — which is most functions — is allocated exactly as before
  and emits **identical bytes**;
* `scratch` blocks (one per struct-returning call site) and the saved
  struct-return pointer keep their existing places after the sorted blocks, so a
  struct call site is addressed exactly as it was;
* nothing about the frame is observable to the program: no displacement is part
  of the language, the ABI, the HKEX header or the kernel object symbol, and the
  emitted instruction is the same one with a shorter ModRM/SIB field.

Ring3 and kernel emission pass `compact_layout=False` (they already refuse every
other N2 pass), which is why their images are byte-identical; §19.3 shows that on
all 59 example programs for both targets.

### 19.2 Where the bytes went

Displacement classes over the fourteen fixed programs in
`examples/algorithms/`, counted from the emitted bytes (one entry per memory
operand; the `REP STOSQ` string operand is not counted):

| memory operands | before (`a3c8978`) | after | change |
| --- | ---: | ---: | ---: |
| plain (no index), `disp32` | 404 / 2,807 B | 142 / 961 B | **−1,846 B** |
| plain (no index), `disp8` | 347 / 1,369 B | 609 / 2,426 B | +1,057 B |
| indexed (SIB), `disp32` | 78 / 546 B | 90 / 620 B | +74 B |
| indexed (SIB), `disp8` | 48 / 235 B | 36 / 175 B | −60 B |

262 of the 404 far scalar accesses moved into the one-byte form. The indexed
column moves the other way for twelve accesses: a two-word array that used to
sit near `rbp` now sits below the scalars (its size puts it last among the small
blocks), so its `SIB` base becomes far. That is the whole of the one regression
in the per-program table below, and it is why the *next* item in
[PERFORMANCE.md](PERFORMANCE.md) is weight-aware placement rather than a bigger
version of this rule.

Per program, `.text` bytes measured from the image itself by
`scripts/benchmark_native.py`:

| Program | before | after | change |
| --- | ---: | ---: | ---: |
| fibonacci | 490 | 490 | 0.0 % |
| rule30 | 1,574 | 1,451 | −7.8 % |
| xoshiro256 | 2,263 | 2,113 | −6.6 % |
| monte-carlo-pi | 1,215 | 1,218 | +0.2 % |
| crc32 | 395 | 395 | 0.0 % |
| sort-search | 905 | 887 | −2.0 % |
| bitset-sieve | 666 | 666 | 0.0 % |
| rle-roundtrip | 957 | 924 | −3.4 % |
| tiny-cpu | 1,533 | 1,368 | −10.8 % |
| graph-bfs | 818 | 797 | −2.6 % |
| min-heap | 1,021 | 923 | −9.6 % |
| hash-table | 1,125 | 1,053 | −6.4 % |
| ring-buffer | 755 | 734 | −2.8 % |
| memory-pool | 1,333 | 1,228 | −7.9 % |
| **total** | **15,050** | **14,247** | **−5.3 %** |

Ten of the fourteen programs shrink, by 2.0 % to 10.8 %; three (fibonacci,
crc32, bitset-sieve) do not move at all, because their whole frame is 80 bytes
or less and every block is inside the short window in either order; and
monte-carlo-pi grows by three bytes for the reason in the displacement table. The eleven fixed kernels are **unchanged to
the byte**: none of them holds a block that source order pushed past −128, so
their function bytes stay at 987 in total and their instruction, memory and
branch counts are exactly as N2.14 left them.

### 19.3 Evidence

**Correctness.**

* `tests/test_native_frame_layout.py` (14 cases, new): the displacement of the
  named binding in both layouts, the frame size being identical, every block
  staying 8-byte aligned and below `rbp`, loop counters drawn from the same
  sorted pool, the *emitted* `MOV [RBP+disp8]` / `MOV [RBP+index*8+disp8]` bytes
  for the short form and their `disp32` bytes with the pass off, a one-word-only
  frame emitting identical bytes in both layouts, determinism, and an execution
  case that runs three fixtures (array and scalar in one frame, division after a
  big array, a bounds fault behind a big array) under **both** layouts and
  requires the same stdout, the same exit status and the same
  `HTMLK_ARRAY_BOUNDS` marker. The byte cases were re-run against a build with
  the layout deliberately pinned to source order: they fail there, so they
  measure the change and not the fixture.
* The whole native suite: 441 tests (427 before, 14 new), 2 skipped, all passing.
* Differential fuzzing vs the unchanged C backend:
  `scripts/test_native_fuzz.py --cases 1200 --seed 20261214` compared 857
  generated programs (343 refused by the checker, 37 runtime faults agreed by
  both backends) with no mismatch. (That is the tally of the generator as of
  this slice; the later generator revisions no longer produce refused cases —
  the 2026-12-30 re-verification compared 5,000 of 5,000 cases with 0 refused
  ([STATUS.md](STATUS.md)), and on `77a39e1` all 1,200 generated programs for
  this seed pass the checker and compile on both backends, 0 refused;
  execution was not re-run there because the host has no C compiler.)
* `scripts/test_native_linux.py`: every Linux example matches the C backend on
  stdout, exit status and stderr, with the mutation arm and both fault arms
  (exit 65 / exit 66) unchanged.
* Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over all 59 example programs for both targets produce **byte-identical**
  images before and after this change — 51 images compiled (the other 67
  program/kind pairs are refused by the checker, identically in both trees) and
  every one matched by SHA-256, which is what `compact_layout=False` is for.

**Timing.** None claimed, and none expected: the same instructions execute, with
a shorter displacement field. Four kernels were re-measured anyway on this host (50,000 calls × 64 rounds, 16 trials, ABBA
backend order, `taskset` on CPU 2) after the change:

| Workload | direct (ms) | gcc -O2 (ms) | direct/gcc |
| --- | ---: | ---: | ---: |
| mix | 11.388 | 11.402 | 0.999 |
| array | 4.434 | 4.407 | 1.006 |
| calls | 3.503 | 3.499 | 1.001 |
| compound | 6.256 | 7.973 | 0.785 |

Those are the same ratios N2.13 and N2.14 recorded, from byte-identical
functions, which is the honest statement: this slice removes bytes, not work.

### 19.4 Not claimed

Not a speed improvement, not a register allocator and not a general frame
optimiser. The rule is one greedy pass over a size list: it cannot know how
often a block is read, so it can push a hot two-word block below sixteen cold
scalars — the twelve indexed accesses and the three-byte program growth above
are that effect, and a weight-aware order was left to the next round rather than
tuned against these fourteen fixtures. §20 is that order. Nothing here changes which values live in
registers, which accesses are guarded, how a fault is reported, or the frame
size, so it does not touch the residency or bounds work of N2.5–N2.13. The size
claim is the per-program table and nothing beyond it: these fourteen programs,
this emitter, these flags, same host.

## 20. N2.16 — frame blocks ordered by weighted access density (2026-12-17)

Linux only, on top of N2.5–N2.15 (`2e9f97a`). No IR, ABI, budget, workflow, site
or LSP change, and no new lowering: the work is inside `compiler/native_x86.py`
(`_make_frame` and two helpers, `_frame_access_weights` and
`_weighted_block_order`) behind the existing `_optimize_operands` gate, so every
accepted Ring3 `HKEX` image and every kernel object keep byte-identical output.

This slice answers §19.4's own limitation. N2.15's rule could not know how often
a block is read, and it said what that cost: in `monte-carlo-pi` a two-word array
used nine times was pushed below sixteen scalars used once, and that program grew
three bytes. The measurement below is the same one §19 used — the emitted bytes —
applied to the remaining question, which is not *how big* a block is but *how
much of the 128-byte window its accesses are worth*.

### 20.1 Rule

**Blocks, sizes, zeroing, scratch blocks, the struct-return slot and the frame
size are unchanged.** Only the order in which the displacements are assigned
changes, inside the same 128 bytes a `disp8` reaches:

* **The window is the budget.** A block placed inside the first 128 bytes below
  `rbp` has every access carried by the one-byte displacement form; a block below
  it carries the four-byte form, which costs three more bytes per access. So the
  placement is a knapsack over 128 bytes: choose the blocks whose accesses the
  window saves the most bytes for.
* **The charge is the memory operands the emitter issues for that block**, counted
  statically from the IR (`_frame_access_weights`). A `<let>` and a `<set>` count
  their store, each read counts one, an array reference counts once for its base
  however its index is computed, each field access counts its block, and a
  bounded loop's hidden counter counts two (its compare and its update). A loop
  does **not** multiply: this is static code size, not run time.
* **The order is by bytes saved per byte of window** — `3 × weight / size`,
  descending — taking each block while it still fits (`_weighted_block_order`).
  Equal density keeps N2.15's order, smaller block first and then source order,
  so a body whose blocks all weigh the same lands exactly where N2.15 put it and
  only a block that is reached more often than a smaller one trades places. A
  block larger than the window can never sit inside it, so it goes after every
  block that fits, however hot it is.
* **A frame that already fits the window is not weighed at all.** When the
  blocks sum to 128 bytes or less, every one of them is inside the window in any
  order, so the order cannot change a byte: those frames keep source order and
  skip the walk the weights would need. Most functions are in that case, which is
  also why the pass costs almost nothing (§20.3).
* Ring3 and kernel emission pass `compact_layout=False` as they do for every
  other N2 pass, and the weights are not even computed there (`_make_frame`
  orders only when it has collected blocks), which §20.3 checks with a mock.

Nothing about the frame is observable to the program: no displacement is part of
the language, the ABI, the HKEX header or a kernel symbol.

### 20.2 Where the bytes went

Per program, `.text` bytes measured from the image itself:

| Program | N2.15 (`a3c8978`) | N2.16 | change |
| --- | ---: | ---: | ---: |
| fibonacci | 490 | 490 | 0 |
| rule30 | 1,451 | 1,451 | 0 |
| xoshiro256 | 2,113 | 2,101 | −12 |
| monte-carlo-pi | 1,218 | 1,212 | **−6** |
| crc32 | 395 | 395 | 0 |
| sort-search | 887 | 866 | −21 |
| bitset-sieve | 666 | 666 | 0 |
| rle-roundtrip | 924 | 924 | 0 |
| tiny-cpu | 1,368 | 1,368 | 0 |
| graph-bfs | 797 | 785 | −12 |
| min-heap | 923 | 923 | 0 |
| hash-table | 1,053 | 1,050 | −3 |
| ring-buffer | 734 | 734 | 0 |
| memory-pool | 1,228 | 1,225 | −3 |
| **total** | **14,247** | **14,190** | **−57 (−0.40 %)** |

Six programs shrink, eight do not move, and **none grows** — `monte-carlo-pi`
included, which is three bytes below N2.14's 1,215 as well as six below N2.15's
1,218.

The same change counted at the operand level (one entry per frame address the
emitter writes: plain `[rbp+disp]` is two or five bytes, indexed
`[rbp+index*8+disp]` three or six):

| memory operands | N2.15 | N2.16 | change |
| --- | ---: | ---: | ---: |
| plain, `disp8` | 606 | 613 | +7 |
| plain, `disp32` | 131 | 124 | −7 |
| indexed, `disp8` | 36 | 48 | +12 |
| indexed, `disp32` | 85 | 73 | −12 |

Nineteen accesses moved from the four-byte form to the one-byte form, seven of
them plain and twelve indexed; at three bytes each that is **57 bytes, which is
the whole measured corpus delta** — the change is accounted for entirely by
those nineteen operands and nothing else moved. (This is a finer count than
§19's whole-instruction census and does not compare with it one for one.)

All eleven fixed benchmark kernels are **byte-identical** to `2e9f97a`: their
whole frame fits the window, so they keep source order and are not weighed (the
rule above), and their function bytes stay at 987 in total.

### 20.3 Evidence

**Correctness.**

* `tests/test_native_frame_weights.py` (17 cases, new): the charge itself (a store
  counts, a read counts, a loop does not multiply, an array reference counts its
  base once, a hidden counter counts two, a field access counts its block), the
  two guards on the order (equal weights are the size order; a block bigger than
  the window goes last however hot), the window's capacity being filled to 128
  and no further, the hot four-word array taking the window while the same source
  under source order leaves it below it, the exact bytes of both (`MOV
  [RBP+R10*8−32]` against `MOV [RBP+R10*8−136]`), determinism, an execution case
  that runs both layouts and compares stdout, status and the `HTMLK_ARRAY_BOUNDS`
  fault, a mock that fails if Ring3 or kernel emission weighs a block, and a
  corpus test that no fixed program may grow while `monte-carlo-pi` must shrink
  (the size-order side is produced by pinning `_make_frame` to source order).
* The byte cases were checked against a build with the order pinned to source
  order: the short form is absent and the long form present there, so they
  measure the change and not the fixture.
* The whole native suite: 458 tests (441 before, 17 new), 2 skipped and the same
  21 environment errors (no `gcc` on this host) as `2e9f97a`.
* `scripts/test_native_frame_order.py` (new, no C compiler needed): 200 generated
  frame-heavy programs (arrays of 1..40 words, up to eight scalars, dynamic
  indexes, one out-of-range index in about one case in seven) with seed
  `20261217` — 200 executed under both layouts, 44 of them ending in the bounds
  fault, **no mismatch** in stdout, stderr or exit status; `.text` 128,885 bytes
  weighted against 129,107 with N2.15's size-only order and 139,379 with source
  order, **smaller in 12 programs and larger in none**. The same run with
  `--cases 400 --seed 777`: 400 compared, 108 faults, no mismatch, 258,590
  against 259,070 and 281,150 bytes, smaller in 28, larger in none.
* `scripts/test_native_fuzz.py`'s own generator and seed, 1,200 cases
  (seed `20261214`): 343 refused, **857 executed under both layouts with
  identical stdout, stderr and exit status**, 37 of them runtime faults. Those
  programs keep their whole frame inside the window, so this is a semantic-parity
  check rather than a layout exercise — none of them changed a byte.
* Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example (118 program/kind pairs, 51 images compiled, 67 refused
  identically in both trees) are **byte-identical** to `2e9f97a` by SHA-256.
* The C-backend differential and the GCC-executed cases are **NOT RUN here** (no
  `gcc` in this container); they run in CI through `scripts/test_native_linux.py`
  and the `gcc`-dependent tests. The layout differential above needs no C
  compiler, which is why it was the local gate for this change.

**Compile cost.** The pass costs one extra IR walk per function, and only for the
functions whose frame is bigger than the window: the fourteen programs compile in
61.2 ms against 60.2 ms on this host (minimum of 24 interleaved runs each, about
0.1 ms per program). Nothing else about compilation changes.

**What the estimate is worth.** The order is driven by a counted estimate, so the
estimate was checked against an exact count: emitting each function once under
the source-order layout, reading every block's real operand count, and using
*those* numbers to order the frame gives 14,187 bytes against 14,190 for the
estimate — three bytes over the whole corpus, so the estimate stands and the
two-pass emission it would take to be exact is not worth the structure.

**Timing.** None claimed, and none expected: the same instructions execute, with
a different displacement value. The eleven fixed kernels were therefore not
re-timed, and this host has no `gcc`/`objcopy` to run
`scripts/benchmark_compute.py` anyway.

### 20.4 The remaining bytes

Two classes are left on the table, and neither is an ordering problem:

* **The window is full.** After the order is applied, 167 accesses (501 bytes)
  still pay the four-byte displacement on blocks small enough to fit the window,
  and 30 (90 bytes) on blocks larger than 128 bytes that no order can move. The
  first number is capacity — those frames simply have more than 128 bytes of
  small blocks — so a better order cannot win them; only a smaller frame (slot
  reuse) or a second base register could.
* **The accumulator copy is untouched.** A census of the emitted instruction
  stream on this revision (counted at the assembler, which is the same stream the
  image contains) puts `MOV r64,r64` at **483 instructions / 1,432 bytes** of the
  14,190, `MOV r64/r32,imm` at 613 / 3,207, and the frame traffic (`MOV` load, store
  and indexed forms) at 775 / 3,716. Removing the accumulator copy needs `RAX`
  itself to be a home for a loop-carried value — a register-allocation decision,
  not a peephole — and is the next slice, not this one. The figure quoted for
  this class in [PERFORMANCE.md](PERFORMANCE.md) before this change (912
  instructions, 3,490 bytes) is not what this count reproduces and is restated
  there rather than repeated.

### 20.5 Not claimed

Not a speed change, not a register allocator, and not a frame-size optimiser: the
frame keeps its blocks, its zeroing and its total size, and only the offsets are
assigned differently. Nothing here changes which values live in registers, which
accesses are guarded or how a fault is reported, so it does not touch the
residency or bounds work of N2.5–N2.13. The charge is an estimate of the operands
per block that a shape it does not know under-counts; §20.3 shows the exact
counts it would take differ by three bytes over the corpus. The size claim is the
per-program table plus the two generated corpora, on this emitter, these fixtures
and this host, and it says nothing about programs outside them or about any other
machine.

## 21. N2.17 — block-loop counter homes, rotated unbounded `<while>` and byte RMW (PR #325, merged 2026-12-22)

Linux only, inside the `_optimize_operands` gate (Ring3 and kernel artifacts stay
byte-identical: 28 Ring3 images and 23 kernel objects, 0-byte diff against
`6aa8c67`). No IR, ABI, budget, workflow or site change; the work is in
`compiler/native_x86.py` with new tests in `tests/test_native_perf_n2.py`.

- **Block-loop counters homed.** A `<let v=.../>` immediately followed by
  `<while test="v < N">` with one `v = v + 1` write and no reference after the
  loop in its block gets a scalar register home. Sequential loops at the same
  depth reuse a register and nested loops take distinct ones. `RBX` joins the
  non-call-free scalar pool (`R12`–`R15`, `RBX`), and qualifying locals are
  ranked by read count before interval colouring.
- **Direct compare.** A comparison whose left operand is already a register home
  and whose right operand is an imm32 literal emits `CMP reg, imm32` (or
  `TEST reg, reg` for zero) instead of reloading through `RAX`.
- **Pooled magic constants.** Synthetic magic reciprocals for a division or
  remainder inside a loop are pooled and emitted as `MUL reg` instead of
  reloading `MOVABS RCX` each iteration.
- **Homed-index bytes addressing.** A bytes load/store with a homed index uses
  `LEA [rbp + idx + disp]` directly, without copying the index through `RAX` or
  push/pop.
- **Rotated unbounded `<while>`.** An unbounded `<while test>` gets one entry
  guard, the body, then a bottom conditional branch back to the body head.
  `break` goes to the end, `continue` goes to the bottom test, and the test is
  evaluated once before entry and once after each body — the source order,
  count and fault order are preserved. The non-optimized path is byte-identical.
- **Byte RMW.** `text[i] = text[i] - imm` on the same bytes array and the same
  homed `VarIR` index, when both accesses are proved safe, lowers to
  `SUB byte [addr], imm8` (exact modulo 256).
- **Magic-remainder scratch.** The dividend is parked in a free caller-saved
  scratch register instead of `PUSH/POP RAX`; registers held by a branchless
  select or by already-loaded inline call arguments are tracked busy.

### 21.1 Benchmarks (from the PR body)

Pinned `taskset -c 2`, 21 trials × 3 passes, median wall time, GCC 11.2.1
`-std=c11 -O2 -static`:

| Case | Before (`6aa8c67`) | After | Delta | HTMLK-C | Before ratio | After ratio |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `bytes-upper-loop` | 8.401 ms | 5.138 ms | −38.8% (0.612×) | 4.653 ms | 1.806× | 1.104× |
| `quicksort-input` (50k) | 7.338 ms | 6.843 ms | −6.7% (0.933×) | 5.633 ms | 1.303× | 1.215× |

Outputs were verified byte-identical against before and the HTMLK-C binary.
This is a Linux-only emitter slice: not a register allocator, and not a speed
claim for other targets.

### 21.2 Verification

`python3 -m unittest discover -s tests -p 'test_native*.py'` — 506 tests OK (7
skipped); `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS;
`python3 scripts/test_native_fuzz.py` — 1200 cases, 857 compared, all matched
the C backend (seed 20261214); `unittest discover -s scripts -p 'test_*.py'` —
79 tests OK; `check_docs.py` and `agent_feature_map.py validate` OK. Two
existing encoding/selection tests were updated for the intended behaviour
changes: the scalar pool now has five homes (with `RBX`) and the frame-weight
emission test derives its index register from the frame instead of hardcoding
`R10`.

## 22. N2.18 — a leaf `<let>` loads straight into its home (2026-12-24)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow or
site change. One rule in `compiler/native_x86.py` (`_emit_leaf_let`, called from
the `LetIR` branch of `_emit_stmt`).

- **Rule.** When a scalar `<let>` has a register home and its value is a leaf
  the backend already knows how to load in one instruction — a scalar local
  (`VarIR`) or a statically proven array element (`ArrayLoadIR` with a literal
  index) — the value is loaded once directly into that home. The
  `MOV dst, RAX` copy and the `MOV RAX, src` reload the accumulator model would
  otherwise emit both disappear; a local whose home is already `dst` emits
  nothing. Literals and field reads stay on the general path.
- **Exactness.** The load is the same one the general path performs for the
  value, so no fault, width normalisation or evaluation order changes: a
  converted initialiser (`u32(x)`) is a `ConvertIR`, not a leaf, and keeps the
  general path. RAX no longer holds the result after the shortcut, so the
  forwarded-load fact (`_forward`) is cleared.
- **Size (fixed kernels, `benchmark_compute.function_bytes` + objdump, 11
  workloads).** Total 288 → 279 instructions, 987 → 960 bytes (−9 / −27 B,
  −2.7 %): `phases` 73 → 66 instructions / 257 → 236 B, `loop-constants`
  22 → 21 / 75 → 72, `invariant-prefix` 21 → 20 / 66 → 63; the other eight
  unchanged. No timing claim: on this host the change is inside the ±1 % noise.
- **Verification.** `python3 -m unittest discover -s tests -p 'test_native*.py'`
  — 511 tests OK (1 skipped), including the five new `LeafLetHomeTests`
  (encoding without `MOV dst, RAX`, printed values and forwarded-load
  invalidation, converted initialiser, static array element, target gate);
  `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS;
  `python3 scripts/test_native_fuzz.py` — all compared cases match the C
  backend; `check_docs.py`, `agent_feature_map.py validate`,
  `roadmap.py --check` OK.
- **What is left.** The general accumulator copy (a `RAX` home for a
  loop-carried value) is still a register-allocation decision and remains the
  next slice; this is a peephole for the leaf initialiser shape only.

## 23. N2.19 — leaf values go straight to their destination and dead copies fold (2026-12-25)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow or
site change. The work is in `compiler/native_x86.py` with new tests in
`tests/test_native_perf_n2.py` and updates to encoding expectations that pinned
superseded bytes. It continues the N2.18 leaf direction and removes part of the
accumulator-copy class N2.16 counted (`MOV r64,r64`): the generic model computes
into `RAX` and copies into a home, and here a leaf value (or a two-operand leaf
operation) names its destination directly instead.

- **Leaf destinations.** A value that is one non-faulting load — a literal, a
  scalar local, a struct field or a statically proven array element — is loaded
  straight into its destination instead of through `RAX`:
  - a `<let>` or `<set>` on a register home: `_emit_leaf_let` now accepts all
    four leaf kinds and the `SetIR` branch calls it after `_emit_scalar_update`
    fails (a literal 0 uses the three-byte `XOR r64, r64` zero idiom; a pooled
    wide literal is copied from its constant home);
  - a static element's home in `<store name="a" index="i" value="..."/>`
    (`MOV home, leaf` instead of `MOV RAX, leaf` / `MOV home, RAX`);
  - `<print value="..."/>` (`MOV RDI, leaf`; the `MOV RDI, RAX` copy is gone);
  - every argument of a call when every parameter is a scalar type and every
    argument is a leaf, provided no argument register is a frame home
    (`MOV rdi, src` instead of `MOV RAX, src` / `PUSH RAX` / `POP rdi`); a
    nested argument keeps the old path unchanged.
  A value the adjacent store-to-load fact already holds in `RAX`
  (`_forwarded_leaf_key`) keeps the accumulator path: `MOV dst, RAX` is one
  instruction and not larger than reloading the slot. `_emit_leaf` also now
  prefers the pooled constant home for a literal before emitting `MOV r64,imm`.
- **Two-operand leaf arithmetic into the destination.** `_emit_leaf_binary`
  extends `_emit_destination_form` (LEA, shift-and-xor): for a 64-bit
  `ADD`/`SUB`/`AND`/`OR`/`XOR`/`MUL` or literal-count `SHL`/`SHR` whose operands
  are both leaves, the destination is the instruction's operand (`MOV dst, left`
  / `op dst, right`, or `op dst, imm32`). A commutative operator may use the
  right operand in place when it already lives in `dst` (`a[0] = a[0] ^ a[1]`
  becomes one `XOR R12, R13`); `-` only does so from the left, because the
  right value would be destroyed before the subtraction. A fully constant
  subtree defers to `_constant_value`, constant-strength forms (`x * 0`,
  `x / 2`, `x % 4`, `x * 2^k`, a shift count >= 64 → zero) are emitted by
  `_reduced_binary`'s own form directly into `dst`, and a forwarded operand
  defers to the accumulator path. Only 64-bit types qualify; 32-bit results
  keep the general path so the width normalisation still runs.
- **Direct compare.** `_emit_compare_operands` compares a homed left operand in
  place against any leaf right operand (`CMP left, right` or `CMP left, RCX`),
  not only against an imm32; a forwarded right operand is named as `RAX`.
- **Copy folding (`_register_locals`).** A top-level `<let name="b"
  value="a"/>` whose source `a` is register-homed and has no further read or
  write after that statement (`ends[a] == starts[b]`) takes `a`'s home; the two
  intervals meet only at the copy position, where the source value becomes the
  same value in the same register and `_emit_leaf_let` emits nothing. Every
  other binding already on that register must still be disjoint from the new
  interval. The eight `<let v_i = v_{i-1}/>` phases of `phases` now share one
  home instead of alternating two (7 copies removed), and `let b = a` with a
  still-read `a` keeps a separate home exactly as before.

### 23.1 Size (fixed kernels and the 14-program corpus)

`benchmark_compute.function_bytes` + `objdump -D -b binary -m i386:x86-64
-M intel`, 11 fixed kernels, at `a7fcd8f` (before) and this slice (after).
Instructions are objdump mnemonics (continuation fragments of long encodings
are not counted as instructions; counting those lines the way §22's total did
adds the same 8 fragments on both sides, 279 → 269):

| Kernel | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| `mix` | 22 / 92 | 22 / 92 | 0 |
| `branch` | 14 / 57 | 14 / 57 | 0 |
| `array` | 29 / 98 | 27 / 92 | −2 / −6 |
| `calls` | 34 / 109 | 34 / 109 | 0 |
| `compound` | 22 / 92 | 22 / 92 | 0 |
| `phases` | 66 / 236 | 59 / 215 | −7 / −21 |
| `dead-stores` | 12 / 41 | 11 / 36 | −1 / −5 |
| `loop-constants` | 21 / 72 | 21 / 72 | 0 |
| `invariant-prefix` | 20 / 63 | 20 / 63 | 0 |
| `local-cse` | 21 / 67 | 21 / 67 | 0 |
| `constant-branch` | 10 / 33 | 10 / 33 | 0 |
| **total** | **271 / 960** | **261 / 928** | **−10 / −32 (−3.7 % / −3.3 %)** |

The `phases` shrink is copy folding (−7 copies); `dead-stores` is the literal
`0` into its home (`XOR R9, R9` against `MOV EAX,0` / `MOV R9,RAX`, −5 bytes);
`array` is the leaf element store `a[0] = x` (`MOV R9, [rbp-8]`) and the
in-place `a[1] = x ^ C` (`MOV R10, [rbp-8]` / `MOVABS RCX, C` / `XOR R10, RCX`).

`.text` bytes from the image and objdump instructions over the whole `.text`
of the 14 algorithm programs in `examples/algorithms/`:

| Program | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| fibonacci | 193 / 665 | 189 / 650 | −4 / −15 |
| rule30 | 433 / 1,588 | 417 / 1,550 | −16 / −38 |
| xoshiro256 | 590 / 2,225 | 555 / 2,169 | −35 / −56 |
| monte-carlo-pi | 403 / 1,382 | 377 / 1,349 | −26 / −33 |
| crc32 | 187 / 630 | 184 / 619 | −3 / −11 |
| sort-search | 282 / 1,057 | 274 / 1,031 | −8 / −26 |
| bitset-sieve | 244 / 857 | 238 / 836 | −6 / −21 |
| rle-roundtrip | 290 / 1,107 | 278 / 1,060 | −12 / −47 |
| tiny-cpu | 425 / 1,559 | 417 / 1,532 | −8 / −27 |
| graph-bfs | 254 / 976 | 248 / 955 | −6 / −21 |
| min-heap | 294 / 1,108 | 288 / 1,086 | −6 / −22 |
| hash-table | 308 / 1,241 | 302 / 1,219 | −6 / −22 |
| ring-buffer | 240 / 916 | 232 / 884 | −8 / −32 |
| memory-pool | 339 / 1,460 | 333 / 1,434 | −6 / −26 |
| **total** | **4,482 / 16,771** | **4,332 / 16,374** | **−150 / −397 (−3.35 % / −2.37 %)** |

All fourteen programs shrink in both counts and none grows. At the assembler
(same stream as the image, including the entry code and emitted helpers) the
classes that moved are `mov_rr` 567 → 474 instructions (1,684 → 1,405 bytes),
`mov_ri` 588 → 554 (3,151 → 2,991), `alu_rr` 347 → 381 (1,041 → 1,143),
`push` 213 → 185 and `pop` 151 → 123; the total is 4,468 → 4,318 instructions
and −397 bytes, which is the whole measured corpus delta.

### 23.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 525 tests OK
  (7 skipped) with a host GCC 11.2.1 (`-static` wrapper) on `PATH`. Without a
  C compiler the same 21 environment errors appear as at `a7fcd8f` and no
  others. New tests: `LeafDestinationTests` (10: literal let zero idiom and
  value, literal `<set>`, field leaf, element-home leaf store, in-place
  element XOR and the `a[0] = a[1] - a[0]` non-commutative case, shift/SUB/AND
  leaf forms with all five homes, homed compare against a slot leaf, `<print>`
  to `RDI`, all-leaf call arguments, and the forwarded leaf keeping
  `MOV RDI, RAX`), `CoalescedCopyTests` (2: chain folded onto one home with no
  home-to-home `mov_rr`, and a still-live source keeping its own home), one
  `TargetGateTests` case (the leaf rules never run for Ring3 or kernel), and
  one allocation test in `tests/test_native_lifetime_homes.py`.
- Encoding expectations updated for intended behaviour changes:
  `tests/test_native_backend.py` (homed element store/print bytes, the partial
  slot reload now `MOV RDI, [rbp-8]`, the distant reload likewise, and the
  spilled-vs-fused difference 8 → 10 bytes), `tests/test_native_literal_array.py`
  (2), `tests/test_native_x86_n29.py` (1: the print loads the element home into
  `RDI`, so no `MOV RAX, home` remains), `tests/test_native_lifetime_homes.py`
  (phases now folds onto one scalar home), and `LeafLetHomeTests.SOURCE` keeps
  `v0` live with a second print so the non-coalesced leaf-let copy is still
  exercised.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS (every
  checked Linux example compiled both ways and compared for stdout, stderr and
  exit status, plus the fault paths); `python3 scripts/test_native_fuzz.py` —
  1,200 generated cases, 343 refused by the checker, **857 executed and all
  matched the C backend** (37 runtime faults agreed), seed `20261214`.
- Two randomized differential runs against the C backend (GCC `-static`),
  both executed and all matched: 120 programs mixing leaf lets, literal and
  element stores, in-place element updates, compares and loops (seed
  `20261225`; 0 refused, 0 mismatches) and 120 copy-chain programs with loops,
  branches and prints (seed `77`; 0 mismatches). 26 hand-written cases also
  matched, covering the non-commutative `a[0] = a[1] - a[0]`, overshift shifts
  (`>> 64`, `<< 64`, `>> 0`), signed `i64` leaf forms, `u32` staying on the
  general path, field leaves, wide-literal adds, all-leaf call arguments, and
  a forwarded print.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example (78 examples × 2 targets: 28 Ring3 images and 23 kernel
  objects compiled, 105 program/kind pairs refused identically in both trees)
  are **byte-identical** to `a7fcd8f` by SHA-256, 0 mismatches.
- Full `python3 -m unittest discover -s tests` in the GCC-less bare container:
  the failure/error set (82 environment-caused entries, no C compiler/Node) is
  identical to `a7fcd8f` over 1,726 tests; `python3 -m unittest discover -s
  scripts -p 'test_*.py'` OK.

### 23.3 Not claimed

No timing is claimed: the instruction counts and byte sizes are exact static
properties of the emitted code, and no wall-clock measurement was taken for
this slice. The slice is not a general register allocator: a value still
computed into `RAX` keeps its `MOV home, RAX` copy, and a loop-carried value in
`RAX` itself (the remaining accumulator-copy item) is a register-allocation
decision that this slice does not make. Copy folding only applies to a
top-level `<let>` whose value is a bare variable whose source dies at that
statement. Nothing changes which accesses are guarded, how faults are
reported, or any Ring3/kernel artifact.

## 24. N2.20 — a 64-bit slot leaf compares against an immediate in place (2026-12-25)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow or
site change. The work is in `compiler/native_x86.py` with new tests in
`tests/test_native_perf_n2.py`. It continues the N2.19 leaf direction on the
comparison path: a 64-bit left operand that is a leaf kept in its stack slot is
compared against a signed imm32 literal with one `CMP qword [rbp+disp], imm32`
instead of `MOV RAX, [rbp+disp]` followed by `CMP RAX, imm32`.

- **`_slot_operand`.** The mirror of `_homed_operand`: returns the displacement
  of a scalar local without a register home (`frame.slots`), a struct field
  (`frame.slots` base + 8 × index) or a statically proven array element whose
  `_static_element` location is `("slot", disp)`. A register home, a pooled
  literal, a `.bss` element and any computed expression return `None` and keep
  the general path. A binding whose type is not a scalar `Type` also returns
  `None`.
- **`_emit_compare_operands`.** After the existing `_homed_operand` branches,
  when the left has no register home, the right is a `_signed_imm32` literal and
  `expr.operand_type.width == 64`, the slot displacement is compared in place
  with the existing `_Assembler.mem_cmp_imm` (reused from the loop counters; no
  new encoding). The forwarded-load fact is cleared because RAX is no longer
  written, and a leaf already forwarded in RAX keeps the accumulator compare.
  The condition table (`operand_type.signed`) is unchanged.
- **Why it is exact.** The left is a leaf (one non-faulting `MOV reg, [rbp+d]`
  on the general path), the right is a literal, so evaluation order and faults
  do not change. `CMP r/m64, imm32` sets the same ZF/SF/OF/CF/PF as
  `CMP r64, imm32`. `_signed_imm32` only admits literals whose sign extension
  reproduces the exact 64-bit pattern. 32-bit comparisons keep the general path
  so their width normalisation still runs.

### 24.1 Size (fixed kernels and the 14-program corpus)

`benchmark_compute.function_bytes` + `objdump -D -b binary -m i386:x86-64
-M intel`, 11 fixed kernels, at `d203ab1` (before) and this slice (after):
**unchanged, 261 instructions / 928 bytes** — every fixed kernel's left operand
is a register home already handled by the N2.19 homed branch.

`.text` bytes from the image and objdump instructions over the whole `.text`
of the 14 algorithm programs in `examples/algorithms/`:

| Program | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| fibonacci | 189 / 650 | 189 / 650 | 0 |
| rule30 | 417 / 1,550 | 416 / 1,548 | −1 / −2 |
| xoshiro256 | 555 / 2,169 | 555 / 2,169 | 0 |
| monte-carlo-pi | 377 / 1,349 | 377 / 1,349 | 0 |
| crc32 | 184 / 619 | 184 / 619 | 0 |
| sort-search | 274 / 1,031 | 273 / 1,029 | −1 / −2 |
| bitset-sieve | 238 / 836 | 238 / 836 | 0 |
| rle-roundtrip | 278 / 1,060 | 278 / 1,060 | 0 |
| tiny-cpu | 417 / 1,532 | 397 / 1,471 | −20 / −61 |
| graph-bfs | 248 / 955 | 248 / 955 | 0 |
| min-heap | 288 / 1,086 | 287 / 1,084 | −1 / −2 |
| hash-table | 302 / 1,219 | 296 / 1,197 | −6 / −22 |
| ring-buffer | 232 / 884 | 231 / 881 | −1 / −3 |
| memory-pool | 333 / 1,434 | 326 / 1,413 | −7 / −21 |
| **total** | **4,332 / 16,374** | **4,295 / 16,261** | **−37 / −113 (−0.85 % / −0.69 %)** |

Seven programs shrink and the other seven are unchanged; none grows. In
`tiny-cpu` the new form appears 20 times, for example `CMP QWORD PTR
[rbp-0x20], 0xffff` and `CMP QWORD PTR [rbp-0x8], 0x7`. A `TEST RAX, RAX` on a
slot value becomes `CMP QWORD PTR [rbp+d], 0` (5 bytes against 7).

### 24.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 532 tests OK
  (1 skipped) with a host GCC on `PATH`. New tests: `SlotCompareTests` (6: the
  single memory `CMP` for a slot scalar, signed and unsigned boundary values for
  u64 and i64, a forwarded leaf keeping the accumulator compare, a register
  home keeping the homed compare, a 32-bit slot compare keeping the general
  path, and field / static slot-element compares in place) and
  `SlotCompareGateTests` (1: `_slot_operand` is never called for Ring3 or
  kernel).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — 1,200 generated cases, 343 refused by
  the checker, **857 executed and all matched the C backend** (37 runtime
  faults agreed), seed `20261214`.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are **byte-identical** to `d203ab1` by SHA-256 (160
  program/kind pairs: 28 Ring3 images, 23 kernel objects compiled, 109 refused
  identically), 0 mismatches.

### 24.3 Not claimed

No timing is claimed: the instruction counts and byte sizes are exact static
properties of the emitted code, and no wall-clock measurement was taken. The
remaining accumulator copy (a value computed into `RAX`, and `RAX` as a home
for a loop-carried value) is unchanged and still a register-allocation
decision. Only 64-bit comparisons with an imm32 literal right operand take the
new path; a slot-to-slot or slot-to-register compare keeps the existing
lowering. Nothing changes which accesses are guarded, how faults are reported,
or any Ring3/kernel artifact.

## 25. N2.21 — a zero literal loads into RAX with the three-byte XOR idiom (2026-12-25)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow or
site change. The work is in `compiler/native_x86.py` with new tests in
`tests/test_native_perf_n2.py`. It finishes the zero-literal direction the leaf
paths started: where the general accumulator lowering loaded a literal zero
into RAX with `MOV EAX, 0` (five bytes), it now emits `XOR RAX, RAX` (three
bytes), the same 64-bit idiom `_emit_leaf` already used (N2.19).

- **`_emit_zero_accumulator`.** One helper: inside the gate it emits
  `XOR RAX, RAX`; outside it the original `MOV` stays with the caller's width
  (`MOV RAX, 0` for a literal load, `MOV EAX, 0` for the array/struct fill),
  so Ring3 and kernel artifacts keep their exact bytes.
- **Callers.** The `LiteralIR` branch of `_emit_expr`, the constant-folding
  branch of `_emit_expr` (`_optimize_constants` reduced a subtree to the value
  0), the zero fill before `REP STOSQ` in `ArrayDeclIR` and in `StructDeclIR`.
  Every other zero-producing path (overshift to zero, `x % -1 == 0`, the
  boolean materialisation in `_emit_bool_op`, the defensive return zero) is
  left unchanged and keeps its `MOV EAX, 0`.
- **Why it is exact.** `XOR RAX, RAX` produces the same 64-bit zero as the
  `MOV` it replaces for every width (zero is zero after normalisation too). It
  writes ZF=1, CF=OF=0 where the MOV wrote no flags. Every caller loads a
  value into RAX, not flags: branches and loops re-test after the load
  (`TEST RAX, RAX` / `_emit_compare_operands`), the select path re-emits its
  condition after both arms, the short-circuit and condition-branch paths
  test each operand right after lowering it, and `REP STOSQ` reads no flags.
  The tests below pin that behaviour on the value paths (prints, compares,
  selects, `and`/`or`, branches, array and struct zero initialisation).

### 25.1 Size (fixed kernels and the 14-program corpus)

`benchmark_compute.function_bytes` + `objdump -D -b binary -m i386:x86-64
-M intel` (mnemonic lines; a wrapped byte column is not an instruction), 11
fixed kernels, at `feb0001` (before) and this slice (after):
**unchanged, 261 instructions / 928 bytes** (their zero literals already took
the leaf or immediate paths).

`.text` bytes from the image and objdump instructions over the whole `.text`
of the 14 algorithm programs in `examples/algorithms/`:

| Program | Before (insns / bytes) | After | Delta |
| --- | ---: | ---: | ---: |
| bitset-sieve | 238 / 836 | 238 / 834 | −2 |
| crc32 | 184 / 619 | 184 / 617 | −2 |
| fibonacci | 189 / 650 | 189 / 644 | −6 |
| graph-bfs | 248 / 955 | 248 / 941 | −14 |
| hash-table | 296 / 1,197 | 296 / 1,171 | −26 |
| memory-pool | 326 / 1,413 | 326 / 1,377 | −36 |
| min-heap | 287 / 1,084 | 287 / 1,076 | −8 |
| monte-carlo-pi | 377 / 1,349 | 377 / 1,341 | −8 |
| ring-buffer | 231 / 881 | 231 / 861 | −20 |
| rle-roundtrip | 278 / 1,060 | 278 / 1,050 | −10 |
| rule30 | 416 / 1,548 | 416 / 1,516 | −32 |
| sort-search | 273 / 1,029 | 273 / 1,019 | −10 |
| tiny-cpu | 397 / 1,471 | 397 / 1,461 | −10 |
| xoshiro256 | 555 / 2,169 | 555 / 2,151 | −18 |
| **total** | **4,295 / 16,261** | **4,295 / 16,059** | **−202 B (−1.24 %)** |

Every program shrinks in bytes; the instruction count is unchanged (one
three-byte `XOR RAX, RAX` replaces one five-byte `MOV EAX, 0`). Ten
`MOV EAX, 0` remain in the corpus, all on the overshift-to-zero path, which
this slice deliberately does not touch.

### 25.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 538 tests OK
  (1 skipped) with a host GCC on `PATH`. New tests: `ZeroLiteralTests` (4: the
  XOR form and no `MOV EAX, 0` for `<print value="0">`, a zero `<let>` and a
  zero `<set>`; the same for a folded constant; a value test over prints,
  compares, a select arm, `and`/`or` conditions, branches and zero arithmetic;
  array and struct zero initialisation before `REP STOSQ`) and
  `ZeroLiteralGateTests` (2: Ring3 and kernel keep the plain `MOV RAX, 0`
  and never emit the XOR, Linux does).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — 1,200 generated cases, 343 refused by
  the checker, **857 executed and all matched the C backend** (37 runtime
  faults agreed), seed `20261214`.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are **byte-identical** to `feb0001` by SHA-256 (160
  program/kind pairs: 51 compiled, 109 refused identically), 0 mismatches.
  One non-gate detail: the array/struct fill keeps `MOV EAX, 0` (32-bit) and a
  literal load keeps `MOV RAX, 0` (the width the original call site used), so
  the helper takes a `bits` argument for the non-gate path.

### 25.3 Not claimed

No timing is claimed: the instruction counts and byte sizes are exact static
properties of the emitted code, and no wall-clock measurement was taken. The
overshift-to-zero, `x % -1` and boolean-materialisation zeros keep their MOV.
The remaining accumulator copy (a value computed into `RAX`, and `RAX` as a
home for a loop-carried value) is unchanged and still a register-allocation
decision. Nothing changes which accesses are guarded, how faults are reported,
or any Ring3/kernel artifact.

## 26. N2.22 — a self xorshift `v = v ^ (v >> k)` is folded in v's own home (2026-12-25)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow or
site change. The work is in `compiler/native_x86.py` with new tests in
`tests/test_native_perf_n2.py`. `_emit_scalar_update` already planned a left
chain of 64-bit updates straight into a register home (``v = v * 3 + 1``,
``v = (v ^ (v >> 7)) * 3 + 1``). One more shape is now planned there: when a
`<set>` is `XOR` with one side `v` itself and the other side `v >> k` for a
literal `k` in `1..63` (either operand order), the whole update becomes three
instructions in the home:

- `MOV RCX, dst` — a copy of the old value, because the shift reads it and the
  XOR then overwrites it; RCX is the only scratch register and never a home;
- `SHR RCX, k` — a logical 64-bit shift by a literal count;
- `XOR dst, RCX` — 64-bit wrapping XOR, no width normalisation needed.

- **Where it is accepted.** Only inside `_emit_scalar_update`, only when the
  destination is a register home of a `u64`/`i64` binding and only when the
  shift is a literal in `1..63`. `k = 0` (identity) and `k >= 64` (the
  language's overshift to zero) stay on the general path. A shift of another
  variable, a left shift, or any other operand shape is unchanged. The shape is
  matched before the generic left-chain plan, so it also fires inside chains
  the pass already accepted, and the pass's own `_forward = None` clears the
  RAX forwarding fact as for every other store to the home.
- **Why it is exact.** For a 64-bit value `v` the language defines `>>` with a
  literal count below the width as the logical shift of the two's-complement
  bit pattern and `^` as the bitwise XOR of that pattern; `SHR` and `XOR` on
  the same 64-bit register are exactly those operations, and the value in RCX
  is the old `v` read before the XOR writes. The three instructions touch only
  `dst`, RCX and flags; nothing between them reads flags. Outside the gate
  (Ring3, kernel) `_emit_scalar_update` returns False before the plan runs, so
  those artifacts keep their exact bytes.
- **Intended side effect.** The pass absorbs the shape, so a chain like
  ``(v ^ (v >> 7)) * 3 + 1`` no longer leaves the xorshift result in RAX for
  the multiply; the multiply names the home instead (`IMUL R8, r10` rather
  than `IMUL RAX, r10`). Three existing encoding tests asserted the old
  register and were updated to the new, still-exact form (see 26.2).

### 26.1 Size (fixed kernels and the 14-program corpus)

`benchmark_compute.function_bytes` + `objdump -D -b binary -m i386:x86-64
-M intel` (mnemonic lines), 11 fixed kernels, at `90709aa` (before) and this
slice (after): **261 → 260 instructions, 928 → 924 bytes** (−1 / −4 B). The
change is in two kernels: `mix` 22 → 21 instructions, 92 → 89 bytes (the three
xorshift updates in the loop now stay in the home, so the `MOV home, RAX`
copy after the multiply and after the add disappears: `MOV RAX, home` /
`SHR RAX, k` / `XOR RAX, home` / `IMUL RAX, r10` / `MOV home, RAX` becomes
`MOV RCX, home` / `SHR RCX, k` / `XOR home, RCX` / `IMUL home, r10`); and
`invariant-prefix` 20 → 20 instructions, 63 → 62 bytes (its `v ^ (v >> 7) + bias`
update becomes the same sequence and its `LEA home, [bias + RAX]` becomes
`ADD home, bias`, one byte shorter). The other nine kernels are unchanged.

`.text` bytes and objdump instructions over the whole `.text` of the 14
algorithm programs in `examples/algorithms/`: **4,295 instructions / 16,059
bytes before and after** (no program in that corpus contains the shape).

### 26.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 546 tests OK
  (1 skipped) with a host GCC on `PATH`. New tests: `HomeXorshiftTests` (7:
  the three-instruction sequence in the home and no `MOV home, RAX`; the
  folded result equals `v ^ (v >> k)` for k = 1, 7, 17, 63 and boundary values
  including `UINT64_MAX` and `1 << 63`; k = 0 and k = 64/65 keep the general
  path and stay exact; commuted `(v >> k) ^ v`; a shift of another home, a
  left shift and a non-self xorshift are not folded; a loop-carried
  `v ^= v >> 13` over 5 iterations; an i64 bitwise xorshift is refused by the
  front end) and `HomeXorshiftGateTests` (1: with `_emit_scalar_update`
  patched off, Ring3 and kernel artifacts are byte-identical and the Linux
  program differs, with the new sequence present and absent from the kernel).
- Updated existing tests (intended emission change, same values): 
  `test_native_caller_saved_lea.DefectInjectionTests.test_a_wrong_self_scale_changes_the_answer`
  and `test_a_wrong_index_scale_changes_the_answer` now store the address form
  into a second home so it still goes through the LEA pass; the injected wrong
  scale still changes the answer (610 → 4491, 217 → 2355).
  `test_native_x86_n29.ConstantPoolEncodingTests.test_the_literal_is_loaded_once_and_named_as_the_operand`
  now expects `IMUL v_home, home` (and asserts `IMUL RAX, home` is gone).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — 1,200 generated cases, 343 refused by
  the checker, **857 executed and all matched the C backend** (37 runtime
  faults agreed), seed `20261214`.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are **byte-identical** to `90709aa` by SHA-256 (160
  program/kind pairs: 51 compiled, 109 refused identically), 0 mismatches.
- Docs checks: `python3 scripts/check_docs.py`, `python3 scripts/roadmap.py
  --check`, `python3 scripts/agent_feature_map.py validate` — OK; `python3 -m
  unittest tests.test_m2_release_status tests.test_agent_docs_sync
  tests.test_htmlk_explain` — 37 tests OK.

### 26.3 Not claimed

No timing is claimed: the instruction counts and byte sizes are exact static
properties of the emitted code, and no wall-clock measurement was taken. The
general accumulator copy (a value computed into `RAX`, and `RAX` as a home for
a loop-carried value) is unchanged and still a register-allocation decision.
Only the single self-xorshift update shape is folded; every other expression
keeps its existing lowering. Nothing changes which accesses are guarded, how
faults are reported, or any Ring3/kernel artifact.


## 27. N2.23 — a slot leaf operand is named by the instruction (2026-12-25)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow
or site change. The work is in `compiler/native_x86.py` with new tests in
`tests/test_native_perf_n2.py`. When one side of a 64-bit ALU, multiply or
compare is a leaf that lives in a frame slot (a scalar slot variable, a struct
field slot, or a static slot array element), the instruction now names that
slot as a memory operand instead of loading it into RCX first:

- `ADD/OR/AND/SUB/XOR/CMP r64, [rbp + disp]` (the `r64, r/m64` opcodes 03, 0B,
  23, 2B, 33, 3B) and `IMUL r64, [rbp + disp]` (REX.W 0F AF /r), through two
  new assembler forms `_Assembler.alu_r64_rmem` and `imul_r64_rmem` that reuse
  `_frame_operand` for the displacement choice. `mov rcx, [rbp + disp]` (4 B)
  + `op rax, rcx` (3 B) becomes one 4-byte instruction.
- **Where it is accepted.** `_emit_binary` right slot leaf, the commutative
  swap branch when the left leaf is a slot, `_emit_compare_operands` for a
  register-homed left side and for the general `cmp rax, [slot]` path. The
  leaf must be one `_slot_operand` accepts (never a register home, a folded
  literal, a `.bss` element or a computed expression) and must not be a
  forwarded leaf (N2.19 keeps that path for its 2-byte gain). Shifts, division
  and the rest of `_RCX_OPERAND_OPERATORS` are unchanged.
- **Why it is exact.** The slot leaf is a single non-faulting load in the
  original path too, and the other side is already in RAX (or in its home for
  the homed compare), so evaluation order and faults do not change. The
  `r64, r/m64` ALU and CMP forms set the same flags as the `r64, r64` forms;
  IMUL sets only CF/OF, which this backend does not read. Slots are always
  64-bit qwords and the expression type is normalised with the same
  `_normalize` call after the operation, so 32-bit expressions keep their
  canonical result. Outside the gate (Ring3, kernel) none of these forms is
  emitted.
- **Intended side effect.** Three existing encoding tests asserted the old
  RCX form and were updated to the new, still-exact form (see 27.2).

### 27.1 Size (fixed kernels and the 14-program corpus)

`benchmark_compute.function_bytes` + `objdump -D -b binary -m i386:x86-64
-M intel` (mnemonic lines), 11 fixed kernels, at `7277945` (before) and this
slice (after): **260 → 258 instructions, 924 → 918 bytes** (−2 / −6 B). The
change is in two kernels: `calls` 34 → 33 instructions, 109 → 106 bytes and
`local-cse` 21 → 20 instructions, 67 → 64 bytes; the other nine are unchanged.
`.text` bytes and objdump instructions over the whole `.text` of the 14
algorithm programs in `examples/algorithms/`: **4,419 → 4,371 instructions
(−48), 16,059 → 15,908 bytes (−151 B, −0.94 %)**; every program is the same
size or smaller and none grows (`xoshiro256` −12 / −36 B, `monte-carlo-pi`
−8 / −24 B, `rule30` −7 / −21 B, `sort-search` −7 / −21 B, `min-heap` −3 / −9 B,
`bitset-sieve` −2 / −13 B, and six more). The `mov rcx, [rbp+d]` + `op rax,
rcx` adjacent pairs fall from 15 to 6.

### 27.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 554 tests OK
  (1 skipped) with a host GCC on `PATH`. New tests: `SlotMemoryOperandTests`
  (7: one memory `add` for a right slot leaf and no `mov rcx` load; the
  commuted left slot leaf; one memory `imul`; `cmp rax, [slot]` and
  `cmp home, [slot]`; signed/unsigned boundary results; a forwarded leaf keeps
  the RCX operand) and `SlotMemoryOperandGateTests` (1: with both new
  assembler forms patched to refuse, Ring3 and kernel artifacts are
  byte-identical and the Linux program raises).
- Updated existing tests (intended emission change, same values):
  `test_native_backend.NativeOperandLoweringEncodingTests.test_a_comparison_test_branches_without_materialising_a_boolean`
  now expects `cmp rax, [rbp-0x10]` + `jae`; `test_native_perf_n2.LeafDestinationTests.test_a_homed_compare_uses_the_leaf_right_in_place`
  now expects `cmp r12, [rbp-8]`; `test_native_x86_n29.RegisterOperandTests.test_a_slot_bound_operand_still_goes_through_rcx`
  is now `test_a_slot_bound_operand_is_named_by_the_multiply` and expects
  `imul rax, [rbp-8]`.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — 1,200 generated cases, 343 refused by
  the checker, 857 executed and all matched the C backend (37 runtime faults
  agreed), seed `20261214`.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical to `7277945` by SHA-256 (160
  program/kind pairs: 51 compiled, 109 refused identically), 0 mismatches.

### 27.3 Not claimed

No timing is claimed: the instruction counts and byte sizes are exact static
properties of the emitted code, and no wall-clock measurement was taken. The
general accumulator copy and the remaining 6 `mov rcx` pairs are unchanged.
Only a slot leaf operand is folded; register-homed leaves and forwarded leaves
keep their existing lowering. Nothing changes which accesses are guarded, how
faults are reported, or any Ring3/kernel artifact.

## 28. N2.24 — a literal slot write is one immediate store (2026-12-26)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow
or site change. The work is in `compiler/native_x86.py` with new tests in
`tests/test_native_perf_n2.py`. When a statement stores a literal into a frame
slot, the instruction names that slot as the destination and carries the
value as an immediate instead of loading it into RAX first:

- `MOV qword [rbp + disp], imm32` (`C7 /0`, sign-extended), through the
  existing `_Assembler.mov_store_imm32`. `MOV eax, imm` (5 B) + `MOV [slot],
  rax` (4 B) becomes one instruction (8 B with a disp8, 11 B with a disp32).
  The value must fit a sign-extended imm32: a literal outside
  `-2**31 .. 2**31-1` keeps the `MOVABS` path.
- **Where it is accepted.** A `<let>` of a literal into a slot-home scalar
  (not a register home, not a coalesced copy), a `<set>` of a literal into a
  slot-home scalar whose left chain does not apply, and a static element store
  of a literal into a slot element. A zero literal keeps the existing
  `XOR reg, reg` + store idiom, which is shorter than the 8-byte immediate
  store.
- **Forwarding is preserved.** A slot literal store clears the `RAX` forwarding
  fact, so when the very next statement in the same body reads that binding
  the old `MOV eax, imm` + `MOV [slot], rax` + copy path is kept instead (the
  copy is 3 bytes against a 4-byte reload). `_literal_forward_skips` makes that
  decision once per statement list, and the same walk is used for a function
  body and the program entry.
- **Why it is exact.** The literal cannot fault, and the store writes the same
  sign-extended 64-bit value the two-instruction path wrote. No register other
  than the slot is written; evaluation order and faults do not change. Outside
  the gate (Ring3, kernel) the path is never taken.

### 28.1 Size (fixed kernels and the 14-program corpus)

`benchmark_compute.function_bytes` + `objdump -D -b binary -m i386:x86-64
-M intel` (mnemonic lines), 11 fixed kernels, at `8ce29e2` (before) and this
slice (after): **266 → 266 instructions, 918 → 918 bytes** (unchanged; no
fixed kernel stores a literal into a slot on this corpus). `.text` bytes and
objdump instructions over the whole `.text` of the 14 algorithm programs in
`examples/algorithms/`: **4,247 → 4,112 instructions (−135), 15,908 → 15,751
bytes (−157 B, −0.99 %)**; every program is the same size or smaller and none
grows (`memory-pool` −25 / −25 B, `hash-table` −22 / −22 B, `tiny-cpu` −16 /
−16 B, `graph-bfs` −14 / −14 B, `ring-buffer` −14 / −14 B, `sort-search` −11 /
−21 B, `crc32` −10 / −10 B, `rle-roundtrip` −9 / −9 B, `min-heap` −8 / −13 B,
`rule30` −3 / −5 B, `xoshiro256` −1 / −6 B, `bitset-sieve` −1 / −1 B,
`fibonacci` −1 / −1 B, `monte-carlo-pi` unchanged).

### 28.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 561 tests OK
  (1 skipped) with a host GCC on `PATH`. New tests: `SlotLiteralStoreTests`
  (6: one immediate store for a slot literal `<let>`; a negative literal as a
  sign-extended immediate; a value outside imm32 keeps the `MOVABS` path; a
  static array element literal store is an immediate; a literal whose next
  statement reads it keeps the forwarding copy; a slot literal `<set>` inside
  a loop is an immediate) and `SlotLiteralStoreGateTests` (1: with
  `_emit_slot_literal` spied, Ring3 and kernel artifacts are byte-identical and
  the Linux program fires the rule).
- Updated existing test (intended emission change, same values):
  `test_native_literal_array.ArrayAddressTests.test_fixed_offset_load_and_store`
  now expects `mov qword [rbp-8], 123` instead of `mov [rbp-8], rax`.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — 857 compared cases, 343 refused by
  the checker, 37 runtime faults agreed, seed `20261214`, PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical to `8ce29e2` by SHA-256 (160
  program/kind pairs: 28 compiled, 132 refused identically), 0 mismatches.

### 28.3 Not claimed

No timing is claimed: the instruction counts and byte sizes are exact static
properties of the emitted code, and no wall-clock measurement was taken. Only
a literal stored into a slot is folded; a register-home literal, a zero
literal, a non-literal value and a literal wider than imm32 keep their existing
lowering. Nothing changes which accesses are guarded, how faults are reported,
or any Ring3/kernel artifact.

## 29. N2.25 — zero a register with the 32-bit XOR idiom (2026-12-26)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow
or site change. The work is in `compiler/native_x86.py` with new tests in
`tests/test_native_perf_n2.py`. When a register is initialised to zero, the
emitter writes `XOR r32, r32` (2 bytes, 3 with a REX prefix) instead of
`MOV r32, 0` (5 or 6 bytes). A 32-bit write zero-extends, so the 64-bit value
is the same zero:

- `_Assembler.zero_r32(reg)` is `_rex(0, reg, 0, reg) + 0x31 + modrm(3, reg, reg)`
  (`31 C0` for EAX, `45 31 E4` for R12D). Registers below 8 take this form;
  a home at R12 or above keeps the existing 64-bit `XOR r64, r64` (3 bytes),
  so the old encoding and its tests stay as they were.
- `_CodeGen._emit_zero_register(reg)` is the gate: inside the gate it emits the
  short form for `reg < 8`, else the existing 64-bit XOR; outside the gate it
  keeps `mov_ri(reg, 0, bits=32)`. Every call site is already inside the gate.
- **Where it is accepted.** The loop-counter home zeroing in `_emit_repeat`
  and `_emit_while`; the `form == "zero"` and overshift-to-zero cases of
  `_emit_scalar_update`; the overshift of `_emit_shift_immediate`; the
  `_FORM_ZERO` constant fold of `_emit_constant_binary`; the `x % -1 == 0`
  result of `_emit_divmod`; the unsigned dividend high half (`RDX`) of
  `_emit_divmod`; and the dynamic overshift-to-zero block of `_emit_shift`.
- **Why it is exact.** The instruction writes the same 64-bit zero: a 32-bit
  register write clears the upper half. It does set flags (ZF=1, CF=OF=0, PF=1)
  where `MOV` leaves them alone, and each site is followed by an instruction
  that defines the flags before any read (a loop-head `CMP`, the `DIV` itself,
  or the normalisation and the next test). Evaluation order, addressing and
  faults do not change.
- **Not changed here.** `_emit_zero_accumulator` (RAX zero literal, the
  3-byte `XOR RAX, RAX` of N2.21) and the literal-zero leaf in `_emit_leaf`
  keep their existing encodings; `ZeroLiteralTests` and the leaf tests assert
  those bytes. That variant (2-byte `XOR EAX, EAX`) is a later slice.

### 29.1 Size (fixed kernels and the 14-program corpus)

`benchmark_compute.function_bytes` over the 11 fixed kernels and `.text` bytes
over the 14 algorithm programs in `examples/algorithms/`, at `1f41001` (before)
and this slice (after): **266 → 266 instructions, 918 → 918 bytes** for the
fixed kernels (no fixed kernel zeroes a register this way) and **15,751 →
15,610 bytes (−141 B, −0.90 %)** over the 14 algorithm programs with the
instruction count unchanged (the same instruction at every site, 5/6 B → 2/3
B). 47 sites in total; no program grows: `bitset-sieve` −21 B, `rule30` −21 B,
`graph-bfs` −15 B, `sort-search` −15 B, `memory-pool` −9 B, `min-heap` −9 B,
`monte-carlo-pi` −9 B, `rle-roundtrip` −9 B, `xoshiro256` −9 B, `fibonacci`
−6 B, `ring-buffer` −6 B, `tiny-cpu` −6 B, `crc32` −3 B, `hash-table` −3 B.

### 29.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 568 tests OK
  (1 skipped) with a host GCC on `PATH`. New tests: `ZeroRegisterTests`
  (6: a loop-counter home is zeroed with the short XOR; an overshift zeroes
  RAX with it; an unsigned divide zeroes RDX with it; a signed `x % -1`
  zeroes RAX with it; the zeroed value is exact after compare, select and
  loop; a home at R12 keeps the 64-bit XOR) and `ZeroRegisterGateTests`
  (1: the short XOR is absent from the Ring3 and kernel images and present in
  the Linux program).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — 857 compared cases, 343 refused by
  the checker, 37 runtime faults agreed, seed `20261214`, PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (160 program/kind pairs), 0 mismatches.

### 29.3 Not claimed

No timing is claimed: the instruction counts and byte sizes are exact static
properties of the emitted code, and no wall-clock measurement was taken. Only
the zero-register sites listed above are folded; the RAX zero literal of
N2.21, the literal-zero leaf, and every non-zero register initialisation keep
their existing lowering. Nothing changes which accesses are guarded, how
faults are reported, or any Ring3/kernel artifact.

## 30. N2.26 — zero registers and the accumulator with the 2-byte 32-bit XOR (2026-12-26)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow
or site change. The work is in `compiler/native_x86.py` with new tests in
`tests/test_native_perf_n2.py`. N2.25 gave the zero-register sites the 32-bit
XOR idiom, but left three families of zero writes on the 3-byte `XOR r64, r64`
(`48 31 C0`) of N2.21: the RAX zero accumulator (`_emit_zero_accumulator`), the
literal-zero leaf load in `_emit_leaf`, and the helper bodies that zero a
register with a hand-written `alu_rr("xor", reg, reg)`. Each of those now takes
the 2-byte `XOR r32, r32` (`31 C0`) when the register is below R8:

- `_emit_zero_accumulator` emits `asm.zero_r32(RAX)` inside the gate (2 B
  instead of 3 B); outside the gate the original `mov_ri(RAX, 0, bits=bits)`
  stays.
- The literal-zero leaf in `_emit_leaf` calls `zero_r32(reg)` for `reg < 8` and
  keeps the 64-bit XOR for a REX register (R8 and above).
- The **17 helper-body sites** that zero a register by hand (`_emit_flush_stdout`
  RAX, `_emit_out_bytes` R8, `_emit_stdin_getc` RAX and RDI, the `input`/`read`
  parsers' RAX/RDX/R8/R9/R10 zeroes, and so on) go through a new
  `_zero_reg_gated(reg)`: inside the gate and `reg < 8` it uses `zero_r32`,
  otherwise (a REX register such as R8 or R10, or any Ring3/kernel artifact)
  the original 64-bit XOR is emitted byte for byte.
- The three `_emit_leaf_binary` zero sites (overshift, `_FORM_ZERO`, the
  strength-reduced shift) now call `_emit_zero_register(dst)` instead of the
  inline 64-bit XOR, and the `ArrayDeclIR` element-home zero loop does too.
- **Why it is exact.** Same argument as N2.25: a 32-bit register write clears
  the upper half, so the 64-bit value is the same zero. Every one of these
  sites is followed by an instruction that defines the flags before any read
  (a `CMP`, a `DIV`, a `TEST`, or the next operation), as in N2.25/N2.21. No
  register other than the zeroed one is written; evaluation order, addressing
  and faults do not change.

### 30.1 Size (fixed kernels and the 14-program corpus)

`benchmark_compute.function_bytes` over the 11 fixed kernels and `.text` bytes
over the 14 algorithm programs in `examples/algorithms/`, at `19a32db` (before)
and this slice (after): **266 → 266 instructions, 918 → 917 bytes** for the
fixed kernels (`array` 92 → 91 B, no other kernel contains the shape) and
**4,367 instructions / 15,610 → 15,492 bytes (−118 B, −0.76 %)** over the 14
algorithm programs with the instruction count unchanged (the same instruction
at every site, 3 B → 2 B). 118 sites in total; no program grows:
`memory-pool` −21 B, `rule30` −17 B, `hash-table` −14 B, `ring-buffer` −11 B,
`xoshiro256` −10 B, `graph-bfs` −8 B, `monte-carlo-pi` −6 B, `rle-roundtrip`
−6 B, `sort-search` −6 B, `tiny-cpu` −6 B, `min-heap` −5 B, `fibonacci` −4 B,
`bitset-sieve` −2 B, `crc32` −2 B.

### 30.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 568 tests OK
  (1 skipped) — plus the new tests: `ZeroAccumulatorShortXorTests` (4: a zero
  literal uses the 2-byte XOR and not the 64-bit one; the helper zero sites
  use the 2-byte XOR; a register at R8 keeps the 64-bit XOR; the short-zero
  values stay exact after compare, select, loop and divide) and
  `ZeroAccumulatorShortXorGateTests` (1: the 2-byte XOR is absent from the
  Ring3 and kernel images and present in the Linux program). Existing
  `ZeroLiteralTests` / `ZeroLiteralGateTests` now expect `zero_r32(RAX)`.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — 857 compared cases, 343 refused by
  the checker, 37 runtime faults agreed, seed `20261214`, PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (160 program/kind pairs), 0 mismatches.

### 30.3 Not claimed

No timing is claimed: the instruction counts and byte sizes are exact static
properties of the emitted code, and no wall-clock measurement was taken. Only
the zero writes listed above are folded; a register at R8 or above, and every
Ring3/kernel artifact, keep their existing encodings. Nothing changes which
accesses are guarded, how faults are reported, or any Ring3/kernel artifact.

## 31. N2.27 — a JMP to the very next byte is not emitted (2026-12-26)

Linux only, inside the `_optimize_operands` gate (which is also where branch
relaxation is on); no IR, ABI, budget, workflow or site change. The work is in
`compiler/native_x86.py` with new tests in `tests/test_native_perf_n2.py`. A
`<halt/>` at the end of the entry body emits `JMP` to the exit label, and the
exit label is bound on the very next byte, so the jump only falls through. The
long form was then shrunk to `EB 00` by the rel8 relaxation of N2.14. A new
`_Assembler._drop_fallthrough_jumps` runs at the head of `relax_branches()`
and deletes every `JMP` (`E9`) whose bound target is already at the byte right
after the jump:

- **Why it is exact.** The jump writes no register, flag or memory and control
  reaches the same byte, so removing it changes nothing observable. Only the
  long `JMP` form is eligible: a conditional branch is still left to the rel8
  relaxation, and a `JMP` whose target is anywhere else keeps its bytes.
- **What moves.** Offsets after a dropped jump shift by its 5 bytes; labels,
  the remaining branches, the `rel32` fixups, the relocations and the recorded
  branch list are all remapped, and the recorded branch list no longer carries
  the dropped site. Nothing is dropped outside the gate: Ring3 and kernel
  images, where relaxation is off, keep every byte exactly.

### 31.1 Size (fixed kernels and the 14-program corpus)

`benchmark_compute.function_bytes` over the 11 fixed kernels and `.text` bytes
over the 14 algorithm programs in `examples/algorithms/`, at `3574bf4` (before)
and this slice (after): the fixed kernels are in fact **unchanged** at **266
instructions / 917 bytes** (no fixed kernel ends in a sitting `<halt/>`), and
the 14 algorithm programs go **4,367 → 4,353 instructions / 15,492 → 15,464
bytes (−14 instructions, −28 B, −0.18 %)**. Every one of the 14 loses exactly
one instruction and two bytes (the `EB 00` that was a pure fallthrough), and no
program grows.

### 31.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 577 tests OK
  (1 skipped), including the new `FallthroughJumpTests` (4: a trailing
  `<halt/>` emits no `EB 00` and the program still prints 1; the exit block is
  still reached and the program ends with status 0; a conditional branch around
  the dropped site still reaches the exit; Ring3 and kernel images keep the
  long `E9 00 00 00 00` and the Linux image no longer has it).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — 857 compared cases, 343 refused by
  the checker, 37 runtime faults agreed, seed `20261214`, PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (160 program/kind pairs), 0 mismatches.

### 31.3 Not claimed

No timing is claimed: the instruction counts and byte sizes are exact static
properties of the emitted code, and no wall-clock measurement was taken. This
is not a jump-threading pass: only a `JMP` whose target is the immediately
following byte is dropped, and only inside the Linux gate. Nothing changes
which accesses are guarded, how faults are reported, or any Ring3/kernel
artifact.

## 32. N2.28 — a forwarded leaf operand operates on itself in RAX (2026-12-26)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow
or site change. The work is in `compiler/native_x86.py` with new tests in
`tests/test_native_perf_n2.py`. When both sides of a 64-bit ALU or multiply
are the same forwarded leaf (`x * x`, `x + x`, `x - x`), the left load has
already put the leaf value into RAX, so the right operand is already in RAX.
The new branch in `_emit_binary` emits a single register-to-register
operation on RAX (`IMUL RAX, RAX` or `op RAX, RAX`) instead of reloading or
copying the value into RCX:

- **Why it is exact.** `_is_forwarded_leaf` means the leaf's value is the
  accumulator copy just produced for the left operand, so `v op v` is the
  same value the slot holds. The branch runs only when the right operand is
  that same forwarded leaf and the operator is a plain ALU op or multiply
  (division, remainder and shifts still read RCX, so they are excluded).
- **What moves.** For `x * x` the old path copied RAX to RCX and multiplied
  by RCX; now it is one `IMUL RAX, RAX`. Ring3 and kernel images, where
  `_optimize_operands` is off, keep every byte exactly.

### 32.1 Size (fixed kernels and the 14-program corpus)

`benchmark_compute.function_bytes` over the 11 fixed kernels and `.text` bytes
over the 14 algorithm programs in `examples/algorithms/`, at `3a58c77`
(before) and this slice (after): the fixed kernels are **unchanged** at
**266 instructions / 917 bytes**, and the 14 algorithm programs go
**4,353 → 4,347 instructions / 15,464 → 15,440 bytes (−6 instructions,
−24 B, −0.16 %)**. Three programs lose 2 instructions / 8 bytes each
(`bitset-sieve`, `monte-carlo-pi`, `xoshiro256`), the other 11 are unchanged,
and no program grows.

### 32.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 582 tests OK
  (1 skipped), including the new `ForwardedLeafSelfOperandTests` (5: `x * x`
  emits `IMUL RAX, RAX` and not `IMUL RAX, RCX` and prints 49; `x + x` /
  `x - x` emit `add rax, rax` / `sub rax, rax`; wide and signed values stay
  exact; a different right leaf keeps the memory operand; Ring3 and kernel
  images never contain the self-operand form).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — 857 compared cases, 343 refused by
  the checker, 37 runtime faults agreed, PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (160 program/kind pairs), 0 mismatches.

### 32.3 Not claimed

No timing is claimed: the instruction counts and byte sizes are exact static
properties of the emitted code, and no wall-clock measurement was taken. The
branch covers only a right operand that is the same forwarded leaf as the
left; a different right operand keeps the N2.23 memory operand.

## 33. N2.29 — ADD/SUB by one use the one-byte shorter INC/DEC form (2026-12-26)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow
or site change. The work is in `compiler/native_x86.py` with new tests in
`tests/test_native_perf_n2.py`. A 64-bit `ADD r, 1` and `SUB r, 1` are three
bytes (`REX.W 83 /0 ib` / `83 /5 ib`); `INC r64` (`FF /0`) and `DEC r64`
(`FF /1`) are two. Every immediate-ALU site — `_emit_binary`, `_apply_leaf_op`
(leaf-destination forms) and the `_emit_scalar_update` chain — now goes through
one helper `_emit_alu_imm`, which picks INC/DEC when the immediate is 1:

- **Why it is exact.** INC/DEC set ZF/SF/OF/PF exactly as ADD/SUB do and write
  the same wrapped 64-bit result. They leave CF alone; nothing in this backend
  reads CF except a comparison branch, and every comparison emits its own CMP
  (which sets CF) before the branch — a scan of the corpus found no INC/DEC
  followed directly by a carry-dependent branch, SETcc or CMOV. Evaluation
  order, faults and width normalisation (`_normalize`) are unchanged.
- **What moves.** Only the encoding width of the instruction: 1 byte per site.
  Ring3 and kernel images, where `_optimize_operands` is off, keep every byte
  exactly.

### 33.1 Size (fixed kernels and the 14-program corpus)

`benchmark_compute.function_bytes` over the 11 fixed kernels and `.text` bytes
over the 14 algorithm programs in `examples/algorithms/`, at `8369eea`
(before) and this slice (after): the fixed kernels go **258 instructions /
917 → 916 bytes**, and the 14 algorithm programs keep **4,092 instructions**
and go **15,440 → 15,377 bytes (−63 B, −0.41 %)**. `memory-pool` −8 B,
`bitset-sieve` −1 B, `crc32` −1 B, `fibonacci` −3 B, `graph-bfs` −4 B,
`hash-table` −3 B, `min-heap` −8 B, `monte-carlo-pi` −3 B, `ring-buffer` −7 B,
`rle-roundtrip` −8 B, `rule30` −4 B, `sort-search` −7 B, `tiny-cpu` −2 B,
`xoshiro256` −4 B; no program grows. No instruction is added or removed.

### 33.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 587 tests OK
  (1 skipped), including the new `IncrementDecrementTests` (5: `x + 1` emits
  `INC RAX` and not `ADD RAX, 1` and prints 6; a loop counter update emits INC
  on its home; `x - 1` emits `DEC RAX`; other immediates keep the ALU form;
  Ring3 and kernel images never contain the INC form).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (160 program/kind pairs), 0 mismatches.

### 33.3 Not claimed

No timing is claimed: the byte counts are exact static properties of the
emitted code and no wall-clock measurement was taken. Only an immediate of 1
takes the short form; other immediates stay on `ADD/SUB r64, imm8/imm32`.

## 34. N2.30 — a shift by one uses the two-byte D1 form (2026-12-26)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow
or site change. The work is in `compiler/native_x86.py` with new tests in
`tests/test_native_perf_n2.py`. A shift by a literal count is
`C1 /4 ib` (SHL), `C1 /5 ib` (SHR) or `C1 /7 ib` (SAR) — four bytes with REX.W.
When the count is 1 the encoding has a short form with no immediate byte:
`D1 /4` (SHL), `D1 /5` (SHR), `D1 /7` (SAR) — three bytes. `shift_imm` and
`sar_imm` now emit that form for count 1.

- **Why it is exact.** `D1 /4`, `D1 /5` and `D1 /7` are the same instructions
  as `C1 /4 ib`, `C1 /5 ib`, `C1 /7 ib` with an implicit count of 1, and set the
  same flags. Count 0 and overshifts are still handled by the callers before
  the encoder, and every other count keeps the C1 form.
- **What moves.** Only the encoding width: 1 byte per shift-by-one site.
  Ring3 and kernel images, where `_optimize_operands` is off, keep every byte
  exactly. Three tests that pinned the old four-byte encoding now expect the
  D1 form.

### 34.1 Size (fixed kernels and the 14-program corpus)

`benchmark_compute.function_bytes` over the 11 fixed kernels and `.text` bytes
over the 14 algorithm programs in `examples/algorithms/`, at `30dafd5`
(before) and this slice (after): the fixed kernels go **258 instructions /
916 → 914 bytes**, and the 14 algorithm programs keep **4,092 instructions**
and go **15,377 → 15,370 bytes (−7 B, −0.05 %)**. `crc32` −2 B, `min-heap` −2 B,
`rule30` −1 B, `sort-search` −1 B, `xoshiro256` −1 B; no program grows and no
instruction is added or removed.

### 34.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 592 tests OK
  (1 skipped), including the new `SingleBitShiftTests` (5: `x >> 1` emits
  `SHR RAX, 1` in the D1 form and not C1; `x << 1` emits `SHL RAX, 1`; other
  counts keep C1; `sar_imm` by one is D1; Ring3 and kernel images never contain
  the D1 shift form).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (160 program/kind pairs), 0 mismatches.

### 34.3 Not claimed

No timing is claimed: the byte counts are exact static properties of the
emitted code and no wall-clock measurement was taken. Only count 1 takes the
short form; other counts stay on `C1 /digit ib`.

## 35. N2.31 — a `<for>` index stored before the body is not reloaded (2026-12-26)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow
or site change. The work is in `compiler/native_x86.py` with new tests in
`tests/test_native_perf_n2.py`. A `<for>` loop writes its index into the
variable's frame slot with `MOV [rbp+disp], RAX` and then runs the body. When
the body starts by reading that index, the emitter used to emit
`MOV RAX, [rbp+disp]` immediately after the store although RAX still holds
the index. The store site now records the forwarding fact
`self._note_forward(("scalar", node.index.id))` — the same adjacency record
the emitter already keeps after a load (N2.7) — so that first read is skipped.

- **Why it is exact.** `_note_forward` stores the assembler position; any
  following instruction or newly bound label changes that position and makes
  `_forwarded_load` false, so only the instruction directly after the store
  can be dropped, and only when it reads the same binding into RAX. A branch
  can reach a label without running the store, and binding that label has
  already invalidated the fact. The store itself is kept, so every later read
  still loads the slot.
- **What moves.** One `MOV RAX, [rbp+disp]` (4 bytes with a disp8 slot) per
  forwarded read: 11 instructions and 50 bytes over the 14-program corpus.
  Ring3 and kernel images keep the operand gate off and are byte-identical.

### 35.1 Size (fixed kernels and the 14-program corpus)

`benchmark_compute.function_bytes` over the 11 fixed kernels and `.text` bytes
over the 14 algorithm programs in `examples/algorithms/`, at `0191e97`
(before) and this slice (after): the fixed kernels stay **258 instructions /
914 bytes**, and the 14 algorithm programs go **4,092 instructions /
15,370 bytes → 4,081 instructions / 15,320 bytes (−11 insns, −50 B, −0.33 %)**.
`bitset-sieve` −4 B, `graph-bfs` −4 B, `memory-pool` −8 B, `rule30` −12 B,
`tiny-cpu` −8 B, `xoshiro256` −14 B; no program grows.

### 35.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 597 tests OK
  (1 skipped), including the new `LoopIndexStoreForwardTests` (5: the first
  read of a `<for>` index is not reloaded and the loop still prints the right
  sum; a body that prints before reading the index still reads it; a
  reassigned index uses its new value; an array store by index keeps its
  bounds check; a gate-off kernel compilation still contains the reload).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (80 example pairs), 0 mismatches.

### 35.3 Not claimed

No timing is claimed: the byte and instruction counts are exact static
properties of the emitted code and no wall-clock measurement was taken. Only
a `<for>` index is forwarded; a general store-to-load elimination across
statements is not part of this slice.

## 36. N2.32 — a u32 XOR, OR, AND or right shift skips the trailing MOV EAX,EAX (2026-12-28)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow
or site change. The work is in `compiler/native_x86.py` with new tests in
`tests/test_native_perf_n2.py`. A 32-bit unsigned result is kept canonical by
`_normalize()`, which emits `MOV EAX,EAX` (89 C0) so the upper half is cleared.
But XOR and OR of two canonical u32 operands, AND with a u32 side, and a right
shift of a u32 left value cannot set a bit above bit 31: the 64-bit
instruction already leaves RAX canonical and the clear would change nothing.
`_normalize_binary(expr)` now asks `_keeps_u32_canonical(expr)` — the result
type is unsigned 32-bit, and the op is XOR/OR with both operands u32, AND with
either side u32, or SHR with a u32 left — and skips the clear when it is true.
ADD, SUB, MUL and SHL still normalize.

- **Why it is exact.** The operand types say the value in RAX is already a
  canonical u32 (0 .. 2**32-1): every u32 producer normalizes, and a u32
  load/store cannot write a bit above bit 31. XOR and OR of two such values,
  AND with one of them, and SHR by any count each stay below 2**32, so the
  omitted `MOV EAX,EAX` only rewrote the same bits.
- **What moves.** 9 x `MOV EAX,EAX` (2 bytes each): `crc32` 6, `rule30` 3.
  Ring3 and kernel images keep the operand gate off and are byte-identical.

### 36.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/` at
`94da102` (before) and this slice (after): **4,336 instructions / 15,320 bytes
→ 4,327 instructions / 15,302 bytes (−9 insns, −18 B, −0.12 %)**; `crc32`
−12 B, `rule30` −6 B; no program grows. The 11 fixed kernels stay 258
instructions / 914 bytes.

### 36.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 601 tests OK
  (1 skipped), including the new `U32CanonicalResultTests` (4: XOR, OR, AND and
  SHR skip the clear; ADD, SHL and MUL keep it; the skipped clear still prints
  the right u32 result; a gate-off kernel compilation keeps the clear).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (80 example pairs), 0 mismatches.

### 36.3 Not claimed

No timing is claimed: the byte and instruction counts are exact static
properties of the emitted code and no wall-clock measurement was taken. Only
the four op shapes above are covered; a general "RAX already canonical" dataflow
(loads, calls, ADD/SUB without overflow proof) is not part of this slice.

## 37. N2.33 — an inlined call's result is computed straight into its destination home (2026-12-28)

Linux only, inside the `_optimize_operands` gate; no IR, ABI, budget, workflow
or site change. The work is in `compiler/native_x86.py` with new tests in
`tests/test_native_perf_n2.py`. A small call-free function (`_small_inline_expression`)
is evaluated in the caller's frame, with its parameters homed in the caller's
registers, and the body's result normally lands in RAX and is then copied to
the destination home. `_emit_destination_form()` now also accepts a `CallIR`:
`_emit_inline_call_destination()` builds the same inline frame (argument setup
is shared with `_emit_call` through `_inline_call_frame()`) and lets the
existing destination forms — the two-operand leaf form, the shift-and-xor form
and the LEA address form — compute the result in `dst` itself. When none of
them applies the general lowering runs and the copy is emitted as before.

- **Why it is exact.** The inline frame and argument evaluation are the ones
  `_emit_call` already used (call-free arguments only, same parameter homes);
  only the place the body's result is computed changes, and each destination
  form is the same transformation N2.13/N2.19 already apply to a plain
  expression with the same operands. If the destination form does not match,
  the old path runs unchanged.
- **What moves.** 8 sites: `mov rax, rbx` / `add rax, rcx` / `mov rbx, rax`
  collapses to `add rbx, rcx` where the inline body is `x + const`, and the
  same for the other leaf shapes. Ring3 and kernel images keep the operand gate
  off and are byte-identical.

### 37.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/` at
`e6bd27f` (before) and this slice (after): **4,327 instructions / 15,302 bytes
→ 4,311 instructions / 15,254 bytes (−16 insns, −48 B, −0.31 %)**;
`monte-carlo-pi` and `xoshiro256` are where the sites are; no program grows.
The 11 fixed kernels stay 258 instructions / 914 bytes.

### 37.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 604 tests OK
  (1 skipped), including the new `InlineCallDestinationTests` (3: the inline
  result lands in the home without the RAX copy; the value is still right; a
  gate-off kernel compilation keeps the accumulator copy).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (80 example pairs), 0 mismatches.

### 37.3 Not claimed

No timing is claimed: the byte and instruction counts are exact static
properties of the emitted code and no wall-clock measurement was taken. Only
inlined (small return-only) calls are covered; a general call-return
destination form is not part of this slice.

## 38. N2.34 — a slot-homed scalar updates in place through a memory destination (2026-12-28)

`_emit_scalar_update()` used to apply its left-chain plan (N2.19/N2.22/N2.24)
only when the updated scalar had a register home. A scalar whose home is a
stack slot — every local past the callee-saved register pool — still emitted
`mov rax, [slot]` / `op rax, …` / `mov [slot], rax`. The plan now also accepts
a slot home: `_emit_scalar_update()` takes `frame.slot(id)` when
`frame.registers` has no register for the binding, and each step of the plan
is emitted as a memory-destination instruction.

- **What is emitted.** New `_Assembler` forms `mem_alu_imm` (group-1 `83`/`81`
  with sign-extended imm8/imm32), `mem_alu_rr` (the r/m, r ALU opcodes),
  `mem_inc_dec` (`FF /0`·`FF /1`) and `mem_shift_imm` (`D1`/`C1`), all on
  `[rbp + disp]`. A slot-to-slot step (`v = v op w`) loads `w` into RAX once
  and applies `op [slot], rax`. A step with no exact memory form (multiply, a
  shift count ≥ 64, an address-form RHS) leaves the whole update on the
  general load / apply / store path, so the plan is applied all-or-nothing.
- **Why it is exact.** Each memory form performs the same 64-bit operation as
  the register form it replaces, on the same operands in the same order; the
  plan's existing rules (a single left chain, non-faulting leaf operands,
  `self._forward = None` after the store) are unchanged. INC/DEC leave CF as
  the register form did; the other flags match the ALU form. Ring3 and kernel
  images keep the operand gate off and are byte-identical.
- **What moves.** 5 sites over the 14-program corpus: `bitset-sieve`
  (`m += p`), `hash-table` (`i = (i + 1) & 7`), `min-heap` (`i++`),
  `rule30` (`row_hash ^= shifted`), `sort-search` (`n--`).

### 38.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/` at
`a62c689` (before) and this slice (after): **4,311 instructions / 15,254 bytes
→ 4,303 instructions / 15,223 bytes (−8 insns, −31 B, −0.20 %)**;
`bitset-sieve` 782→778 B, `hash-table` 1121→1112 B, `min-heap` 1028→1021 B,
`rule30` 1427→1423 B, `sort-search` 946→939 B; no program grows. The 11 fixed
kernels stay 258 instructions / 914 bytes.

### 38.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 607 tests OK
  (1 skipped), including the new `SlotDestinationUpdateTests` (3: a slot
  update uses the memory-destination form; the value is still right; a
  gate-off kernel compilation keeps the load / apply / store path).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (80 example pairs), 0 mismatches.

### 38.3 Not claimed

No timing is claimed: the byte and instruction counts are exact static
properties of the emitted code and no wall-clock measurement was taken. Array
element stores (`a[i] = a[i] + 1`) and the `mov eax,imm32; mov [slot],rax`
constant store are not part of this slice.

## 39. N2.35 — three more u32 results skip the trailing MOV EAX,EAX (2026-12-28)

N2.32 skipped the u32 normalizing clear for u32 XOR/OR/AND/SHR binary results.
Three more producers of an unsigned 32-bit value cannot leave a bit above bit
31 set, so the trailing `MOV EAX,EAX` would rewrite the same bits:

- **Constant-strength forms** (`_keeps_constant_form_u32`): an unsigned 32-bit
  `_FORM_ZERO` (0), `_FORM_SHR` (a logical right shift) or `_FORM_AND` (a
  low-bit mask) — e.g. `shift % 64`, which `_reduced_binary` turns into an AND
  mask — stays below 2**32. SHL, LEA and the signed forms can leave the range
  and keep the clear.
- **A u32 conversion of a wide logical right shift** (`_keeps_u32_after_convert`):
  `u32(x >> k)` for a u64 `x` and a literal `k` with 32 ≤ k < 64 is below
  2**32, so the u32 truncation yields the same value.
- **A call returning u32** (`_normalize_call_result`): the callee's own u32
  `<return>` expression is already canonical in RAX (the same invariant
  N2.32's binary rule rests on) and the epilogue does not touch RAX, so the
  clear at the call site is redundant. A boolean or non-u32 return keeps the
  clear.

- **Why it is exact.** Each rule names a value range the language semantics
  already guarantee (a logical shift right or a low-bit mask of an unsigned
  32-bit value, a shift right by ≥ 32 of a u64, the u32 return invariant) and
  only the redundant clear is dropped; everything else in the lowering is
  unchanged. Ring3 and kernel images keep the operand gate off and are
  byte-identical.
- **What moves.** 4 sites over the 14-program corpus: `crc32` (a u32 function
  call result) and `rule30` (`shift % 64`, `u32(seed >> 63)`, a u32 function
  call result). SHL, SUB and a genuine u64-to-u32 truncation keep their clear.

### 39.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/` at
`4378f65` (before) and this slice (after): **4,303 instructions / 15,223 bytes
→ 4,299 instructions / 15,215 bytes (−4 insns, −8 B)**; `crc32` 579→577 B
(176→175 insns) and `rule30` 1,423→1,417 B (414→411 insns); no program grows.
The 11 fixed kernels stay 258 instructions / 914 bytes.

### 39.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 612 tests OK
  (1 skipped), including the new `U32NormalizeResidualTests` (5: each of the
  three shapes skips the clear; the values stay exact; a gate-off kernel keeps
  the clears).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (80 example pairs), 0 mismatches.

### 39.3 Not claimed

No timing is claimed. A u32 SHL or SUB result, and a genuine u64-to-u32
truncation of a variable, keep their clear.

## 40. N2.36 — a slot-homed array element updates in place (2026-12-28)

N2.34 let a scalar whose home is a stack slot update through a
memory-destination instruction. The same shape appears for a statically
indexed array element that kept its stack slot: `a[i] = a[i] + 1` was lowered
as load / apply / store on the element slot.

- **The rule** (`_emit_slot_element_update`, called from `_emit_store`'s
  `kind == "slot"` branch after `_emit_slot_literal`): the stored value is a
  u64/i64 `BinaryIR` whose one side is an `ArrayLoadIR` of the **same array**
  at the **same literal index** with `BoundsRule.STATIC_IN_RANGE`, and whose
  other side is a `LiteralIR` that fits a sign-extended imm32. `+1` / `-1`
  become `INC` / `DEC QWORD PTR [rbp+disp]` (`mem_inc_dec`); other constants
  become `ADD/OR/AND/SUB/XOR QWORD PTR [rbp+disp], imm32` (`mem_alu_imm`). SUB
  only when the load is the left operand.
- **Why it is exact.** A literal index in range is a fixed slot with no bounds
  check and no fault, and the literal operand has no side effect, so the
  evaluation order of the original load / apply / store is unchanged. The
  array id and index literal must match, so only the same element is updated.
  Everything stays inside the `_optimize_operands` gate; Ring3 and kernel
  images keep the gate off and are byte-identical.
- **What moves.** 4 sites over the 14-program corpus: `monte-carlo-pi`
  (`mc_counts[0/1]`, 2 sites) and `xoshiro256` (2 sites). A computed index
  (`bins[bin_idx]`) or a slot operand (`a[i] = a[i] + v`) stays on the general
  path.

### 40.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/` at
`bd93d1d` (before) and this slice (after): **4,299 instructions / 15,215 bytes
→ 4,291 instructions / 15,187 bytes (−8 insns, −28 B)**; `monte-carlo-pi`
368→364 insns (1,265→1,251 B) and `xoshiro256` 555→551 insns (2,037→2,023 B);
no program grows. The 11 fixed kernels stay 258 instructions / 914 bytes.

### 40.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 615 tests OK
  (1 skipped), including the new `SlotElementUpdateTests` (3: the slot element
  update uses the memory-destination form; the values stay exact; a gate-off
  kernel keeps the load / apply / store).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (80 example pairs), 0 mismatches.

### 40.3 Not claimed

No timing is claimed: the byte and instruction counts are exact static
properties of the emitted code and no wall-clock measurement was taken. A
computed index and a non-literal operand are not part of this slice.


## 41. N2.37 — a slot-homed local stores a leaf register directly (2026-12-28)

`_emit_slot_literal` (N2.24) stores a literal straight into a slot. The same
shape appears when a slot-homed local is bound from a leaf value that already
lives in a register — a register home, a pooled wide literal or a statically
proven element home: `<let>`/`<set>` lowered it as `MOV RAX, reg` plus
`MOV [slot], RAX`.

- **The rule** (`_emit_slot_leaf`, called from the `<let>` and `<set>` slot
  branches after `_emit_slot_literal`): when the bound value has a register
  home (`_homed_operand`) and is not already forwarded in RAX, store that
  register straight into the slot (`MOV [rbp+disp], reg` via `mov_store`).
  A leaf still in memory (a slot local, a struct field) keeps the general
  path, which would only trade one load for the other.
- **Why it is exact.** The register already holds the value with the same
  fault behaviour as the general load, and nothing reads RAX afterwards, so
  evaluation order is unchanged. The forwarding fact is cleared because RAX
  no longer holds the result. Everything stays inside the
  `_optimize_operands` gate; Ring3 and kernel images keep the gate off and
  are byte-identical.
- **What moves.** 4 sites over the 14-program corpus (−4 insns, −12 B): a
  slot-homed local bound from a register-resident leaf no longer emits the
  `MOV RAX, reg` copy.

### 41.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**4,291 instructions / 15,187 bytes → 4,287 instructions / 15,175 bytes
(−4 insns, −12 B)**; `min-heap` 293 → 292 insns (1,021 → 1,018 B) and
`sort-search` 265 → 262 insns (939 → 930 B); no program grows. The 11 fixed
kernels stay 258 instructions / 914 bytes.

### 41.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 618 tests OK
  (1 skipped), including the new `SlotLeafStoreTests` (3: the direct store
  is used; the value is still right; a gate-off kernel keeps the accumulator
  store).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (80 example pairs), 0 mismatches.

### 41.3 Not claimed

No timing is claimed: the byte and instruction counts are exact static
properties of the emitted code and no wall-clock measurement was taken. A
leaf still in memory is not part of this slice.


## 42. N2.38 — a computed-index array element updates in place (2026-12-28)

N2.36 did `a[i] = a[i] op k` in place when the index was a statically proven
literal. The same shape appears with a variable index: `<store name="a"
index="i" value="a[i] + k"/>` lowers as a guarded load, the literal ALU and a
store through the same index.

- **The rule** (`_emit_indexed_element_update`, called from `_emit_store`
  after the static-element branch): when the index is a `VarIR` binding and
  the stored value is that same binding's element (`ArrayLoadIR` with the same
  array and the same index binding) combined with a sign-extended imm32
  literal (ADD/OR/AND/SUB/XOR; SUB only with the load on the left), one guard
  and `INC/DEC [rbp + index*8 + disp]` or `op [rbp + index*8 + disp], imm32`
  replace the load / apply / store round trip. A register-homed index names
  that register directly; otherwise the index is evaluated into RAX as usual.
- **Why it is exact.** The store and the load check the same binding against
  the same length at the same point, the literal cannot fault, and the element
  is a 64-bit word, so one guard where the load's guard was taken preserves
  the fault order. The index binding is not written between them. The
  forwarding fact is cleared because RAX no longer holds the result.
  Everything stays inside the `_optimize_operands` gate; Ring3 and kernel
  images keep the gate off and are byte-identical.
- **What moves.** 3 sites over the 14-program corpus (−25 insns, −84 B):
  `xoshiro256` `bins[bin_idx] += 1`, `rle-roundtrip` `counts[last] += 1`, and
  `memory-pool` `generation[i] += 1`.

### 42.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**4,287 instructions / 15,175 bytes → 4,262 instructions / 15,091 bytes
(−25 insns, −84 B)**; `xoshiro256` 551 → 541 insns (2,023 → 1,993 B),
`rle-roundtrip` 288 → 278 insns (1,010 → 977 B), `memory-pool` 337 → 332 insns
(1,298 → 1,277 B); no program grows. The 11 fixed kernels stay 258
instructions / 914 bytes.

### 42.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 622 tests OK
  (1 skipped), including the new `IndexedElementUpdateTests` (4: the memory
  destination form is used; the value is still right; a different index
  binding keeps the general store; a gate-off kernel keeps the load / apply /
  store).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (80 example pairs), 0 mismatches.

### 42.3 Not claimed

No timing is claimed: the byte and instruction counts are exact static
properties of the emitted code and no wall-clock measurement was taken. A
literal index stays with N2.36; a non-literal operand or a byte element is not
part of this slice.


## 43. N2.39 — a zero store reuses an RAX that is already zero (2026-12-28)

N2.24 gave a literal store its immediate form and left zero with `XOR EAX,
EAX` plus `MOV [slot], RAX` (two instructions, six bytes). Consecutive zero
stores repeated the XOR each time although RAX was still zero.

- **The rule** (`_rax_zero_at`, `_emit_zero_accumulator`,
  `_note_rax_zero_kept`): after the gate's `XOR EAX, EAX` the codegen records
  the assembler position. Any instruction or newly bound label moves the
  position, so the fact invalidates itself. The emitters that provably leave
  RAX alone — `MOV [rbp+disp], RAX`, `MOV [rbp+disp], imm32`, `MOV [rbp+disp],
  reg`, `XOR r, r` for another register and the array element stores — carry
  the recorded position forward. When `_emit_zero_accumulator` runs at that
  same position it returns without emitting, so the following store carries
  the zero on its own.
- **Why it is exact.** RAX already holds the 64-bit zero; `XOR EAX, EAX` would
  only rewrite the same zero. No branch, SETcc or CMOV reads flags set before
  a literal load, so skipping the flag-setting XOR is unobservable. Everything
  stays inside the `_optimize_operands` gate; Ring3 and kernel images keep the
  gate off and are byte-identical.
- **What moves.** 28 sites over the 14-program corpus (−28 insns, −56 B):
  `rule30` and `memory-pool` (−7 each), `xoshiro256` (−5), `ring-buffer` (−3),
  `graph-bfs`, `hash-table`, `monte-carlo-pi` (−2 each).

### 43.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**4,262 instructions / 15,091 bytes → 4,234 instructions / 15,035 bytes
(−28 insns, −56 B, −0.37 %)**; `graph-bfs` 251 → 249 insns (894 → 890 B),
`hash-table` 301 → 299 (1,112 → 1,108 B), `memory-pool` 332 → 325 (1,277 →
1,263 B), `monte-carlo-pi` 364 → 362 (1,251 → 1,247 B), `ring-buffer` 234 →
231 (818 → 812 B), `rule30` 411 → 404 (1,417 → 1,403 B), `xoshiro256` 541 →
536 (1,993 → 1,983 B); no program grows. The 11 fixed kernels stay 258
instructions / 914 bytes.

### 43.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 626 tests OK
  (1 skipped), including the new `ZeroRaxReuseTests` (4: consecutive zero
  stores share one zeroing; the value is still right; a clobbered RAX zeroes
  again; a gate-off kernel keeps each zeroing).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS.
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (78 example pairs), 0 mismatches.

### 43.3 Not claimed

No timing is claimed: the byte and instruction counts are exact static
properties of the emitted code and no wall-clock measurement was taken. Zero
written by other paths (the array zero-initialiser's `REP STOS`) is not part of
this slice, and a zero store after any instruction that writes RAX keeps its
own XOR.

## 44. N2.40 — a zero store after the array zeroing reuses its zero RAX (2026-12-28)

The array and struct zero-initialiser zeroes RAX with `XOR EAX, EAX`, clears
the storage with `REP STOSQ`, and the next literal-zero store emitted another
`XOR EAX, EAX` although `REP STOSQ` never writes RAX.

- **The rule** (`ArrayDeclIR`, `StructDeclIR`, `_note_rax_zero_kept`): both
  zero-initialiser sites record the assembler position just before
  `asm.rep_stosq()` and carry the zero-RAX fact forward after it. The next
  `_emit_zero_accumulator` at that position returns without emitting, so the
  following store carries the zero on its own.
- **Why it is exact.** `REP STOSQ` writes only to `[RDI]` and decrements RCX;
  RAX still holds the 64-bit zero. Everything stays inside the
  `_optimize_operands` gate; Ring3 and kernel images keep the gate off and are
  byte-identical.
- **What moves.** 15 sites over the 14-program corpus (−15 insns, −30 B):
  `hash-table`, `memory-pool` and `sort-search` (−2 each); `fibonacci`,
  `graph-bfs`, `min-heap`, `monte-carlo-pi`, `ring-buffer`, `rle-roundtrip`,
  `rule30`, `tiny-cpu` and `xoshiro256` (−1 each); `bitset-sieve` and `crc32`
  are unchanged.

### 44.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**4,234 instructions / 15,035 bytes → 4,219 instructions / 15,005 bytes
(−15 insns, −30 B, −0.20 %)**; `fibonacci` 189 → 188 insns (628 → 626 B),
`graph-bfs` 249 → 248 (890 → 888 B), `hash-table` 299 → 297 (1,108 → 1,104 B),
`memory-pool` 325 → 323 (1,263 → 1,259 B), `min-heap` 292 → 291 (1,018 →
1,016 B), `monte-carlo-pi` 362 → 361 (1,247 → 1,245 B), `ring-buffer` 231 →
230 (812 → 810 B), `rle-roundtrip` 278 → 277 (977 → 975 B), `rule30` 404 →
403 (1,403 → 1,401 B), `sort-search` 262 → 260 (930 → 926 B), `tiny-cpu` 400
→ 399 (1,421 → 1,419 B), `xoshiro256` 536 → 535 (1,983 → 1,981 B); no program
grows. The 11 fixed kernels stay 258 instructions / 914 bytes.

### 44.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 630 tests OK
  (1 skipped), including the new `RepStosZeroRaxReuseTests` (4: a zero store
  after array zeroing reuses the zero RAX; a struct zeroing carries the zero
  to a following zero store; the value is still right; a gate-off kernel
  keeps each zeroing).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over every example are byte-identical (39 compiled example images: 16
  Ring3, 23 kernel), 0 mismatches.

### 44.3 Not claimed

No timing is claimed: the byte and instruction counts are exact static
properties of the emitted code and no wall-clock measurement was taken. Zero
written by other paths keeps its own XOR, and a zero store after any
instruction that writes RAX zeroes again.

## 45. N2.41 — a nested commutative operand spills the left to a scratch register (2026-12-28)

A non-leaf right operand of a commutative binary op — `ADD`, `MUL`, `AND`,
`OR`, `XOR` — used to spill the left value with `PUSH RAX`, compute the right
into RAX, copy it with `MOV RCX, RAX` and restore the left with `POP RAX`.
The right operand is call-free, so the stack round trip buys nothing.

- **The rule** (`_emit_right_operand`, `_emit_binary`,
  `_emit_compare_operands`, `_call_free_expr`): with `_optimize_operands` on,
  a call-free RHS of a commutative operator moves the left into the first
  free caller-saved scratch (`R8`, `R9`, `R10`, `R11`, `RSI`, `RDI`) with
  `MOV scratch, RAX`, evaluates the RHS under `_reserve_scratch(scratch)` and
  returns that scratch as the operand. `_emit_right_operand` now returns the
  source register; a comparison of that form emits `CMP scratch, RAX`, keeping
  left-minus-right. `SUB` and the RCX-operand shifts and divides keep the
  PUSH/POP path, and so does an RHS that contains a call.
- **Why it is exact.** The scratch is picked outside `frame.homes()`,
  `self._reserved` and `self._scratch_busy`, so it holds no language value and
  no reserved register; the RHS is call-free, so no returning call can clobber
  it, and the fault helpers never return. Ring3 and kernel emission keep the
  gate off and are byte-identical.

### 45.1 Size (the 14-algorithm corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**4,219 instructions / 15,005 bytes → 4,187 instructions / 14,973 bytes
(−32 insns, −32 B, −0.21 %)**; `bitset-sieve` 232 → 230 insns (778 → 776 B),
`fibonacci` 188 → 186 (626 → 624 B), `memory-pool` 323 → 321 (1,259 → 1,257 B),
`min-heap` 291 → 289 (1,016 → 1,014 B), `monte-carlo-pi` 361 → 357 (1,245 →
1,241 B), `rle-roundtrip` 277 → 275 (975 → 973 B), `rule30` 403 → 397 (1,401 →
1,395 B), `tiny-cpu` 399 → 395 (1,419 → 1,415 B), `xoshiro256` 535 → 527
(1,981 → 1,973 B); `crc32`, `graph-bfs`, `hash-table`, `ring-buffer` and
`sort-search` are unchanged, and no program grows. The fixed kernels are
byte-identical (§45.2).

### 45.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 635 tests OK
  (1 skipped), including the new `ScratchSpillTests` (5: a nested commutative
  RHS spills the left to a scratch register; the value is still right; a
  comparison compares the scratch against the right operand in source order; a
  RHS with a call keeps the PUSH/POP spill; a gate-off kernel keeps it) and the
  updated `NativeOperandLoweringEncodingTests` (the non-leaf boundary is now
  8 bytes, not 10).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` (28) and
  `compile_kernel_source` (23) over every example are byte-identical to
  N2.40 — 51 images, 0 mismatches.

### 45.3 Not claimed

No timing is claimed: the byte and instruction counts are exact static
properties of the emitted code and no wall-clock measurement was taken. `SUB`
with a non-leaf RHS, an RHS that calls a function, and the RCX-operand
shifts and divides still use the PUSH/POP spill.

## 46. N2.42 — a zero-start `<for>` index is its loop counter register (2026-12-28)

A `<for name="i" from="0" to="N">` loop whose counter already lives in a
register (`_loop_counter_homes`) still gave its index binding a separate
8-byte stack slot, and copied the counter into that slot at the top of every
iteration. When the loop starts at zero and the body never writes the index
binding, the binding's value is the counter register itself for the whole
body.

- **The rule** (`_loop_index_alias_homes`, `_make_frame`, `_emit_repeat`):
  with `_optimize_operands` on, a `RepeatIR` whose index exists, whose `first`
  is `None` or `0`, that has a register counter home (`id(node) in counters`),
  and whose body never `<set>`s the index binding, aliases the index binding
  id to that counter register in a copy of `frame.registers`. The slot layout
  then skips the index binding's 8-byte slot, and `_emit_repeat` omits the
  loop-head index store block entirely; the body reads the index from the
  counter home register like any other register-homed local.
- **Why it is exact.** The counter home is `XOR home, home` followed by
  `CMP home, count; JAE end`, so the home always equals the index value; the
  alias names a register that was already in `frame.homes()`, so the home set
  does not change. A non-zero `first` (`ADD RAX, first` path), a reassigned
  index binding (`<set name="i">` keeps the slot and its new value) and a
  loop without a register counter home (e.g. the callee-saved pool already
  taken by scalar homes) keep the previous slot store. `<break>`/`<continue>`
  leave the counter alone and the advance still does `INC home`. Ring3 and
  kernel emission keep the gate off and are byte-identical.

### 46.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**4,187 instructions / 14,973 bytes → 4,143 instructions / 14,756 bytes
(−44 insns, −217 B, −1.45 %)**; `bitset-sieve` 230 → 225 insns (776 → 755 B),
`graph-bfs` 248 → 240 (888 → 852 B), `memory-pool` 321 → 311 (1,257 →
1,187 B), `rule30` 397 → 380 (1,395 → 1,325 B), `tiny-cpu` 395 → 391 (1,415 →
1,395 B); `crc32`, `fibonacci`, `hash-table`, `min-heap`, `monte-carlo-pi`,
`ring-buffer`, `rle-roundtrip`, `sort-search` and `xoshiro256` are unchanged,
and no program grows. The 11 fixed kernels stay 258 instructions / 914 bytes.

### 46.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 639 tests OK
  (1 skipped), including the new `LoopIndexRegisterAliasTests` (4: a
  zero-start index needs no slot and its value is right; a non-zero start
  keeps its slot store; a reassigned index keeps its slot and new value; a
  gate-off kernel keeps the index store) and the updated
  `LoopIndexStoreForwardTests` (now `from="2"`, where the store still exists)
  and `IndexedElementUpdateTests` (the indexed element update now indexes on
  the counter home RBX, not RAX).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` (28) and
  `compile_kernel_source` (23) over every example are byte-identical to
  N2.41 — 51 images, 0 mismatches.

### 46.3 Not claimed

No timing is claimed: the byte and instruction counts are exact static
properties of the emitted code and no wall-clock measurement was taken. A
`<for>` with a non-zero `first`, a reassigned index binding, or no register
counter home still keeps the index slot and its store; the N2.31 index-store
forwarding rule (§35) still applies to those loops.

## 47. N2.43 — the Linux runtime helpers drop a dead frame and redundant moves (2026-12-28)

Every Linux image carries the buffered-stdout helpers it uses, so a wasted
instruction in a helper is paid once per program. Three helper bodies had one:

- **`write_fd` (`_emit_write_fd`)**: it pushed a stack frame it never used and
  copied its arguments into R8/R9/R10 so the write loop could rebuild the
  syscall's rdi/rsi/rdx every iteration. The loop instead reorders its
  arguments once into the syscall registers themselves (rdi=fd, rsi=buf,
  rdx=count) and keeps the remaining pointer/count there; the kernel leaves
  rsi and rdx intact across a syscall. Only R10 (the saved fd) is still
  clobbered, so `flush_stdout` saves R10 alone instead of R8-R10, and the
  frame push/pop/leave disappears.
- **`out_bytes` (`_emit_out_bytes`)**: the append path copied the length into
  RDX so it survived `REP MOVSB`, then copied RDX to RCX. It now moves the
  length straight to RCX, adds RCX to the buffered count before `REP MOVSB`
  consumes RCX, and keeps the pointer move as before.
- **`print_u64` / `eprint_u64` (`_emit_print_u64`, `_emit_eprint_u64`)**: the
  digit span was measured as `end - start` and then incremented with
  `ADD RSI, 1` to include the trailing newline. The saved end pointer R8 is
  now RBP, one byte past the newline at `[rbp-1]`, so the subtraction already
  includes it and the ADD disappears.

These helper bodies are emitted only for the optimized Linux target (Ring3
reports and kernel printing use their own helpers), so Ring3 and kernel
artifacts are untouched.

### 47.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**4,143 instructions / 14,756 bytes → 3,989 instructions / 14,392 bytes
(−154 insns, −364 B, −2.47 %)**; every one of the 14 programs shrinks by
exactly 11 instructions / 26 bytes (one copy of each helper per program), and
no program grows. The 11 fixed kernels stay 258 instructions / 914 bytes
(they extract the function body only and carry no helpers).

### 47.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 644 tests OK
  (1 skipped), including the new `HelperSizeTrimTests` (5: write_fd uses the
  syscall registers with no frame and flush_stdout saves only R10; out_bytes
  adds the length before REP MOVSB; print_u64 measures the newline span
  without an ADD; two runs check stdout/stderr including a >64 KiB buffered
  flush through write_fd).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` (28) and
  `compile_kernel_source` (23) over every example are byte-identical to
  N2.42 — 51 images, 0 mismatches.

### 47.3 Not claimed

No timing is claimed. The write_fd loop still issues one write syscall per
short write and stops on the first error as before; only its argument moves
and dead frame were removed. The helper change is a static code-size trim,
not a throughput change.

## 48. N2.44 — the Linux helpers swap their arguments with XCHG and keep the span in RBP (2026-12-28)

Three more register moves inside the Linux runtime helpers are paid once per
program, because every image carries one copy of each helper it uses:

- **`write_fd` (`_emit_write_fd`)**: it reordered `(bytes, length, fd)` into
  the syscall's `(fd, buf, count)` through `R10`, so it clobbered R10 and
  `flush_stdout` had to save and restore it around every call. Two `XCHG`
  instructions now do the same swap in place (`xchg rdi, rdx` then `xchg
  rsi, rdx`) and the failed-write check `cmp r10, 1` becomes `cmp rdi, 1`,
  because the syscall leaves RDI equal to the file descriptor. write_fd
  clobbers no register but its own loop state, so `flush_stdout` drops its
  `push r10` / `pop r10` pair.
- **`print_u64` / `eprint_u64` (`_emit_print_u64`, `_emit_eprint_u64`)**: the
  saved end pointer was a copy of RBP in R8 (`mov r8, rbp`) that only ever
  reached `mov rsi, r8`. The span now reads RBP directly (`mov rsi, rbp`), so
  the copy disappears.

These helper bodies are emitted only for the optimized Linux target (Ring3
reports and kernel printing use their own helpers), so Ring3 and kernel
artifacts are untouched.

### 48.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**3,989 instructions / 14,392 bytes → 3,919 instructions / 14,210 bytes
(−70 insns, −182 B, −1.26 %)**; every one of the 14 programs shrinks by
exactly 5 instructions / 13 bytes (write_fd −2 insns: four movs to two XCHG,
−6 B; flush_stdout −2 insns: push/pop R10, −4 B; print_u64 −1 insn: the R8
copy, −3 B; and cmp rdi,1 is one byte shorter than cmp r10,1), and no program
grows. The 11 fixed kernels stay 258 instructions / 914 bytes (they extract
the function body only and carry no helpers).

### 48.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 649 tests OK
  (1 skipped), including the new `HelperRegisterTrimTests` (5: write_fd's
  xchg pair and rdi compare with no R10; flush_stdout's push/pop R10 gone;
  print_u64's R8 copy gone; a run over 0, 9, 10, 2^64−1, stderr and a >64 KiB
  buffered flush; the kernel image never carries the xchg pair) and the
  updated `HelperSizeTrimTests` assertions.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` (28) and
  `compile_kernel_source` (23) over every example are byte-identical to
  N2.43 — 51 images, 0 mismatches.

### 48.3 Not claimed

No timing is claimed: the instruction and byte counts are exact static
properties of the emitted code and no wall-clock measurement was taken.
write_fd still issues one write syscall per short write and stops on the first
error as before; the change only removes the temporary register and the
caller-side save.


## 49. N2.45 — the range proof sees guard clauses, loop invariants and shift counts (2026-12-29)

The static range proof behind array-bounds and over-shift checks
(`_proven_array_bounds`, `_index_range`) learned several more facts, and the
code generator above it now spends them:

- **Unsigned SHR and DIV bounds** (`_index_range`): an unsigned `u64 >> k`
  lies in `0 .. (2^64−1)>>k` regardless of the left range (k ≥ 64 stays 0 as
  before), and an unsigned constant division `a // d` (d > 0) is monotone, so
  its result lies in `[lo//d, hi//d]`. Signed forms are untouched.
  `xoshiro256`'s `bins[r >> 61]` and `bitset-sieve`'s `p / 64` lose their
  checks.
- **Guard-clause facts**: after an `if` with no `else` whose body always
  leaves (`_always_terminates`: break/continue/return/halt, or an if with
  both arms leaving), the statements that follow know the test was false —
  the negation of unsigned `var op const` comparisons (GE/GT/LT/LE), the
  negation of an `or` as the negation of each term, and `== c` trimming the
  endpoint of an existing interval.
- **Loop invariants**: a variable whose value at the loop head and after
  every `<set>` in the body stays inside an interval is widened to the fixed
  point (the union of the entry interval and each assigned value's interval,
  computed under the current facts). Loop-test facts still apply only inside
  the body; after the loop only the invariant interval remains. A variable
  with no range or a non-`<set>` write is dropped; if the union has not
  settled within 8 rounds that variable is dropped and the rest recomputed,
  and if it still does not settle the result is `{}`.
- **Over-shift checks**: when the shift count's proven upper bound is below
  the width, the `cmp rcx, 0x40; jae; jmp; xor` sequence is dropped and only
  `shl/shr rax, cl` remains (10 sites).
- **Free widening**: a `ConvertIR` that widens an unsigned u32 to u64 is
  free — the backend invariant keeps u32 values zero-extended in the 64-bit
  register and the 64-bit path does not normalize (`_widening_u32_to_u64`).
- **Branch merge**: when both arms continue, a variable's fact is the
  interval union of the two exit facts, and only when both exist; a
  one-sided exit keeps the continuing side's fact, and the alternative path
  is computed under the negated test. This replaces the old "drop every
  written variable" rule conservatively.
- **Computed-index array loads as leaves**: a slot-array load whose bounds
  are `STATIC_IN_RANGE` or `_unguarded`, and whose index lives in a register
  home (frame homes do not survive calls), is one
  `mov dst, [rbp + idx*8 + disp]`; if the index register is the destination
  the old path stays.
- **Leaf ALU right operand in RCX**: a 64-bit leaf-ALU right operand such as
  `x & const` is `mov rcx, left; op rcx, imm` instead of push/pop and an RAX
  round trip; this now also admits unsigned `% 2^k` (`_FORM_AND`) and
  `_FORM_SHR`. That exposed a latent bug in `_emit_leaf_binary`'s `_FORM_AND`
  arm, which treated the already-masked `argument` (e.g. 3 for `% 4`) as a
  bit count (`mask = (1 << argument) - 1`); the arm was unreachable while
  MOD/DIV were refused up front, and the HOT_ARRAY execution test caught the
  overflow as a SIGSEGV. The arm now uses `argument` as the mask and
  `argument.bit_length()` for the wide case.

All of this sits under `_optimize_operands` (the Linux optimization target);
Ring3 and kernel emission are byte-identical.

### 49.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**3,919 instructions / 14,210 bytes → 3,686 instructions / 13,468 bytes
(−233 insns, −742 B, −5.22 % bytes, −5.95 % instructions)**. Per program
(instructions/bytes): `bitset-sieve` 209/716 → 168/581 (−41/−135), `tiny-cpu`
375/1,356 → 329/1,204 (−46/−152), `hash-table` 281/1,065 → 240/931
(−41/−134), `rule30` 364/1,286 → 332/1,188 (−32/−98), `ring-buffer` 214/771
→ 192/690 (−22/−81), `xoshiro256` 511/1,934 → 489/1,859 (−22/−75),
`monte-carlo-pi` 341/1,202 → 332/1,179 (−9/−23), `memory-pool` 295/1,148 →
289/1,134 (−6/−14), `graph-bfs` 224/813 → 219/797 (−5/−16), `crc32` 159/538 →
155/534 (−4/−4), `fibonacci` 170/585 → 166/578 (−4/−7), `sort-search` 244/887
→ 243/884 (−1/−3); `min-heap` and `rle-roundtrip` are unchanged. A removed
check also lets an unreferenced `fault_array_bounds` helper and its message
data drop out, so several deltas are larger than the check alone. The 11
fixed kernels stay 258 instructions / 914 bytes.

### 49.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 649 tests OK
  (1 skipped). `test_native_proven_bounds.py`'s
  `test_a_write_with_no_provable_range_drops_the_fact` now uses
  `(i + 8) / 2`, because the loop-invariant proof really does show
  `(i + 4) / 2` stays in `0..3`; the tests that patch
  `_proven_array_bounds` take its new optional `shifts` argument.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` (28) and
  `compile_kernel_source` (23) over every example are byte-identical to
  N2.44 — 51 images, 0 mismatches.
- `python3 scripts/check_docs.py` — OK.

### 49.3 Not claimed

No timing is claimed: the instruction and byte counts are exact static
properties of the emitted code and no wall-clock measurement was taken.
Reusing a runtime guard fact within the same block or statement (a separate
candidate) is not part of this slice; the proof only removes checks it can
prove statically. Relational bounds such as `size ≤ 16` or `child < size`
are still not inferred, so most remaining fault guards stay. A general
`mov eax, eax` removal for u32 values is not added.

## 50. N2.46 — the range proof bounds loop counters, iterations and guarded cases (2026-12-29)

This slice widens the static proof from N2.45 so it can bound more loop
indexes and drop the remaining u32 clears that its own ranges prove
redundant. Everything stays under `_optimize_operands` (Linux only); Ring3
and kernel emission is byte-identical.

- **Narrowing conversion keeps its range** (`_index_range`): a narrowing
  `ConvertIR` whose source interval already fits the target's unsigned range
  carries the interval over, so `u32(col)` for a `<for>` counter in `0..30`
  is provably below 2**31 instead of unknown.
- **A u32 result proven to fit skips its clear**: `_proven_array_bounds` also
  returns the identities of unsigned 32-bit `BinaryIR`/`ConvertIR` nodes whose
  interval is known (`exact_u32`); `_normalize_binary` and the `ConvertIR`
  lowering skip `MOV EAX,EAX` for them. `rule30`'s `u32(col)` and
  `64 - s` (after `if (s == 0) { return }`) lose their clear; `left << 2`
  and `center << 1` can still leave 32 bits and keep theirs.
- **Test facts on both operand orders and ranged bounds**:
  `_test_range_facts` now answers `var > const` / `var >= const` and
  `== const`, and reads the tightening side of a bound's interval
  (`bound[1]` for an upper bound, `bound[0]` for a lower bound) instead of
  requiring a singleton. This also fixes a latent inversion in the
  right-variable branch, where `n > i` produced `i >= n + 1` instead of
  `i <= n - 1`; both orders now agree and a test locks it. `_negated_test_facts`
  uses the same ranged bounds.
- **Loop invariants**: the fixpoint scans the body in order, so a `<let>`
  inside the loop (e.g. `parent = (i - 1) / 2`) is usable in a `<set>`, and
  it uses test-refined facts while iterating. A growing side is widened
  straight to the loop test's own bound so a counting loop settles in one
  step. The pass returns head ranges (test-true, for the body) and exit
  ranges (the entry range unioned with every assigned value, for after the
  loop), and an `if` inside the body applies its negated test on the
  fall-through path. A variable assigned inside a nested loop is left out of
  the bounded-increment rule, and a nested loop's writes are dropped from the
  scan's local facts before its body is read.
- **Iteration caps**: a `<repeat times=n>` runs at most `n` times, a Linux
  `<while max=n>` stops its counter at `n`, and a while test `p < n` (or
  `<=`, `>`, `>=`) whose counter the body advances once unconditionally by
  one caps the iterations from `p`'s entry range. Under an iteration cap, a
  binding whose every assignment is a literal or `x + k` (same unsigned
  binding, `k >= 0`) is bounded by `max(entry, literals) + k * iterations`
  (`iterations - 1` at the body head).
- **Conditional guard implications**: after an `if` whose body does not
  always leave, the facts at the end of its body are recorded as "if the
  test holds and the branch completes normally". When later facts prove that
  test true (a `== c` switch case), those facts are intersected in; a write
  to a binding the condition reads drops the implication, and a write to a
  binding it constrains drops only that one implied fact.

### 50.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**3,686 instructions / 13,468 bytes → 3,519 instructions / 12,867 bytes
(−167 insns, −601 B, −4.46 % bytes, −4.53 % instructions)**. Per program
(instructions/bytes): `min-heap` 273/975 → 220/790 (−53/−185), `rle-roundtrip`
259/934 → 218/783 (−41/−151), `tiny-cpu` 329/1,204 → 300/1,100 (−29/−104),
`fibonacci` 166/578 → 149/513 (−17/−65), `sort-search` 243/884 → 227/821
(−16/−63), `graph-bfs` 219/797 → 210/768 (−9/−29), `rule30` 332/1,188 →
330/1,184 (−2/−4); the other seven programs are unchanged. The 11 fixed kernels stay 258 instructions /
914 bytes. Runtime bounds-check sites in the 14 programs drop from 38 to 5
(`graph-bfs` 3, `rle-roundtrip` 1, `sort-search` 1); where the last check in
a program disappears the `fault_array_bounds` helper and its message data go
with it.

### 50.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 655 tests OK
  (1 skipped). New tests cover the bounded increment, the `max=` iteration
  cap, a ranged test bound, both operand orders of a comparison, a guarded
  switch case, and the proven-fitting u32 conversion; the tests that patch
  `_proven_array_bounds` take its new optional `exact_u32` argument. Two
  proof tests changed because the proof got stronger: the `i != 4` loop with
  `max="4"` is now provably below 4, and `(i + 4) / 2` is now bounded, so
  those negatives use `max="8"` and `(i + 8) / 2`; the u32 clear test uses a
  value above 2**31 so its add/shift/multiply still can leave 32 bits.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` (28) and
  `compile_kernel_source` (23) over every example are byte-identical to
  N2.45 — 51 images, 0 mismatches.
- `python3 scripts/check_docs.py` — OK.

### 50.3 Not claimed

No timing is claimed. Runtime bounds-guard fact reuse (a separate candidate)
is not part of this slice. Array-element ranges and relational bounds are
still not inferred, so the five remaining checks stay: `graph-bfs`'s
`edges[u]` / `dist[u]` need the range of values stored in `queue`, and
`queue[tail]` needs the array's contents; `rle-roundtrip`'s `decoded[written]`
needs `counts[r]`; `sort-search`'s `items[mid]` needs `lo <= mid < hi`.

## 51. N2.47 — array contents and relational bounds join the range proof; literal arrays skip the zero fill (2026-12-29)

This slice widens the static proof to the values stored in an array and to a
relational loop fact, skips a dead zero fill for fully literal-initialized
arrays, and sends the remaining bounds and divide-by-zero guards straight to
their fault helper. It also fixes the subtracted-index interval. Everything
stays under `_optimize_operands` (Linux only); Ring3 and kernel emission is
byte-identical.

- **Array contents bound a load used as an index**: `_proven_array_bounds`
  tracks a flow-insensitive hull of each fixed-length unsigned scalar array's
  element values. It starts at `0` (the declaration zero-fills the array), takes
  the hull of every stored value's interval, merges both branches of an `if`,
  and is included in the loop-invariant fixpoint as a written binding so a load
  at the loop head sees the hull of every value the body stores. Arrays passed
  to a call are excluded (a callee could write them), and an unknown stored
  value drops the array's content fact. `_index_range` answers an
  `ArrayLoadIR` from that hull, so `graph-bfs`'s `edges[u]` and `dist[u]`
  (with `u = queue[head]` and `queue` holding only `start` and `for` counters)
  lose their checks.
- **Relational bounds and the binary-search midpoint**: a loop test
  `a < b` (both unsigned variables) records a `("diff", b, a)` interval at the
  loop head, invalidated whenever either binding is written; `_index_range`
  uses it when subtracting the two variables, and `_midpoint_range` proves
  `lo + (hi - lo) / k` (`k >= 2`) lies in `lo .. hi - 1` when `hi > lo`.
  `sort-search`'s `items[mid]` check disappears. The loop-invariant fixpoint
  also assumes the loop test's relation fact at the head, so `hi`'s range
  settles through `hi = mid` on its own instead of leaning on the subtraction
  interval. A branch whose test facts are disjoint from the current facts is
  unreachable; `_merge_facts` now keeps the refined fact there so dead code
  still has a definite value (the `tiny-cpu` `op == 7` case stays proven when
  the array content shows `op <= 6`).
- **A fully literal-initialized array skips its zero fill**:
  `_fully_literal_initialized` finds a declaration immediately followed by
  literal-index, literal-value stores covering every slot (`<array values=...>`
  lowers exactly this way). On Linux the emitter skips both the `REP STOSQ`
  and any element-home zeroing for that declaration, because every slot is
  overwritten before any read and the stores cannot fault. Partial
  initializers keep the fill.
- **Subtracted index intervals use the far endpoints**: `_index_range`
  computed a difference of two ranges as `left[0] - other[0] .. left[1] -
  other[1]`, which can make an empty interval (`high < low`) when the ranges
  overlap. With that form an access `a[i - j]` for two `0..7` counters was
  proven in `0..0` and its runtime check was dropped, although the subtraction
  wraps to a huge unsigned index. The interval is `left[0] - other[1] ..
  left[1] - other[0]`, then intersected with the relation fact above. The
  interval is only answered when the whole difference stays in range, so the
  underflowing access keeps its check.
- **Bounds and divide guards branch straight to the fault helper**: under the
  gate, `_guard_index` and `_guard_register` emit `CMP r, bound; JAE
  fault_array_bounds` (2 instructions, 10 B) instead of `CMP; JB ok; CALL; UD2;
  ok:` (4 instructions, 13 B), and `_emit_divmod` uses `TEST RCX,RCX; JE
  fault_divide_by_zero` in place of the inline call. The helper never returns
  (`flush_stdout`, write the marker, `exit_group`), so the branch condition is
  the exact complement of the old one.

### 51.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**3,519 instructions / 12,867 bytes → 3,424 instructions / 12,493 bytes
(−95 insns, −374 B, −2.91 % bytes, −2.70 % instructions)**. Per program
(instructions/bytes): `sort-search` 227/821 → 208/742 (−19/−79), `graph-bfs`
210/768 → 193/699 (−17/−69), `hash-table` 240/931 → 229/885 (−11/−46),
`memory-pool` 289/1,134 → 278/1,088 (−11/−46), `ring-buffer` 192/690 →
185/661 (−7/−29), `xoshiro256` 489/1,859 → 483/1,842 (−6/−17), `monte-carlo-pi`
332/1,179 → 327/1,164 (−5/−15), `rle-roundtrip` 218/783 → 213/768 (−5/−15),
`rule30` 330/1,184 → 326/1,167 (−4/−17), `crc32` 155/534 → 151/520 (−4/−14),
`min-heap` 220/790 → 217/778 (−3/−12), `tiny-cpu` 300/1,100 → 297/1,085
(−3/−15); `bitset-sieve` and `fibonacci` are unchanged. The 11 fixed kernels
stay 258 instructions / 914 bytes. Runtime bounds-check sites in the 14
programs drop from 5 to 2 (`graph-bfs` 1, `rle-roundtrip` 1). By piece:
array-content and relational proofs are −21 insns / −89 B (3,498 / 12,778);
the literal-array zero-fill skip is −66 insns / −273 B (3,453 / 12,594); both
together are 3,432 / 12,505; the guard-branch change takes the last −8 insns /
−12 B (3,424 / 12,493), and the interval fix is 0 / 0.

### 51.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 660 tests OK
  (1 skipped). New tests cover an array-content index bound (positive and two
  negatives), the binary-search midpoint bound (strict versus `<=` test), the
  fully initialized array skipping the zero fill, the subtracted-index interval
  (guard kept when the ranges overlap, `64 - s` proven only when the length
  covers it) and the underflowing `a[i - j]` access that still exits with the
  bounds status and marker; the emitted-branch test in
  `test_native_caller_saved_lea.py` accepts the gate's `JAE` guard and checks
  that the inline `UD2` is gone; the u32 clear test uses a value above 2**31.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over the examples are byte-identical to N2.46 — 0 mismatches.
- `python3 scripts/check_docs.py` — OK.

### 51.3 Not claimed

No timing is claimed. The two remaining checks stay: `graph-bfs`'s
`queue[tail]` needs the queue's fill count (each vertex enqueued once), and
`rle-roundtrip`'s `decoded[written]` needs the sum of `counts` bounded by the
input length. The same one-branch guard form for the `<input>` fault call sites
is not applied (no corpus program reads input). A relation beyond `a < b` and
the midpoint shape, and general nested-local register homes, are not added.

## 52. N2.48 — a register-homed add/sub folds into LEA and an array store keeps its index in RCX (2026-12-29)

This slice folds two short codegen sequences: a move followed by an immediate
add/sub on the same register becomes one `LEA`, and a local array store whose
index is a slot-homed scalar loads the index straight into RCX instead of
pushing it around the value. Both stay under `_optimize_operands` (Linux
only); Ring3 and kernel emission is byte-identical.

- **`MOV dst, reg; ADD/SUB dst, imm` becomes `LEA dst, [reg + imm]`**:
  `_Assembler.lea_disp` encodes `LEA r64, [base + disp]` (disp8 when it fits,
  RSP/R12 base through a SIB byte with no index, RBP/R13 base with an explicit
  displacement). Three emitters use it: `_emit_leaf_binary` (destination form,
  when the left operand is a register home different from both the destination
  and the right home), `_emit_binary` (accumulator form for a variable left
  that is not already forwarded in RAX, so the one-instruction INC/DEC form
  stays), and `_emit_for` (loop-index init `home + first` with
  `0 < first < 2**31`). Only U64/I64 results are folded, so no 32-bit
  normalization is skipped, and the signed displacement must fit imm32 (SUB
  negates the immediate before the range check). LEA writes no flags, which
  is safe here because this backend never reads the arithmetic flags of an
  add/sub: every conditional branch emits its own CMP/TEST first.
- **An array store keeps its slot-homed index in RCX**: when the index of a
  plain local fixed-length non-bytes array store is a slot `VarIR` and the
  bounds are static or already proven unguarded, the old path loaded the
  index into RAX, pushed it, lowered the value and popped the index into RCX.
  The new path loads the index straight into RCX (never a language home) and
  lowers the value into RAX unchanged, then stores `[array + rcx*8 + disp]`.
  `_rcx_free_value` admits only value shapes whose lowering is known to use
  RAX alone — literal, variable, field, a local fixed-length non-bytes array
  load with a simple index, or a variable/field plus or minus a literal.
  Calls, division, variable shifts, comparisons, bytes buffers and static
  arrays are rejected because their lowering may write RCX. No guard runs
  between the index load and the store (bounds are static or proven), and the
  Linux guard helper itself only uses RAX.

### 52.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**3,424 instructions / 12,493 bytes → 3,407 instructions / 12,463 bytes
(−17 insns, −30 B, −0.50 % instructions, −0.24 % bytes)**. Per program
(instructions/bytes): `min-heap` 217/778 → 213/770 (−4/−8), `tiny-cpu`
297/1,085 → 293/1,081 (−4/−4), `rule30` 326/1,167 → 323/1,162 (−3/−5),
`fibonacci` 149/513 → 147/510 (−2/−3), `sort-search` 208/742 → 206/740
(−2/−2), `rle-roundtrip` 213/768 → 212/763 (−1/−5), `bitset-sieve` 168/581 →
167/578 (−1/−3); the other seven programs are unchanged. The 11 fixed kernels
stay 258 instructions / 914 bytes. Runtime bounds-check sites stay 2
(`graph-bfs` 1, `rle-roundtrip` 1). By piece: the LEA fold is −7 insns / −16 B
(3,417 / 12,477), and the RCX-index store is the remaining −10 insns / −14 B
(including short-branch relaxation after the removed instructions).

### 52.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 663 tests OK
  (1 skipped). New tests cover the LEA encoder bytes (R12/R13 bases, zero
  displacement, disp32), the register-homed accumulator fold, the destination
  form, and the slot-homed left that keeps the immediate ALU form.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over the examples are byte-identical to N2.47 — 51 images, 0 mismatches.
- `python3 scripts/check_docs.py` — OK.

### 52.3 Not claimed

No timing is claimed. Duplicate slot loads where RAX still holds the slot are
not folded (needs an RAX-value fact across compare, branch, push and indexed
store). The two longer `push rax … pop rcx` pairs whose value is a binary of
two array loads are not caught (the right-operand scratch selection could pick
RCX), and `MOV reg; XOR/SHR/AND imm` has no LEA form. The remaining two
runtime bounds checks (`graph-bfs` `queue[tail]`, `rle-roundtrip`
`decoded[written]`) stay: both need invariants outside the interval domain.

## 53. N2.49 — a literal array is one data-blob copy, and the Linux helpers shrink their encodings (2026-12-29)

This slice replaces the per-element immediate stores of a fully literal
`<array values=...>` with one `REP MOVSB` from a packed read-only blob, and
trims two Linux helper encodings. All three stay under `_optimize_operands` /
`_optimize_constants` (Linux only); Ring3 and kernel emission is
byte-identical.

- **A literal array initialises with one blob copy**:
  `_literal_array_initializers` recognises an `ArrayDeclIR` whose following
  `StoreIR`s are literal-index, literal-value stores covering every slot once
  in order (length ≥ 3, element type `u64`/`i64`/`u32`/`i32`, every value a
  signed imm32 — 32-bit element types reject negatives — so the packed
  8-byte little-endian slot equals the canonical 64-bit slot form the
  per-element path writes). The declaration emits `MOV esi, blob;
  LEA rdi, [slot]; MOV ecx, 8*n; REP MOVSB` (four instructions instead of two
  per element) and the stores are skipped by node id while the binding is
  recorded as copied in this frame, so a declaration that does not take the
  path (a register-homed element, or RSI/RDI in `frame.homes()`) still emits
  its stores. An all-zero literal array keeps the declaration's own
  `REP STOSQ` zero fill and skips the stores with no data blob.
- **`print_u64` digit loop**: the two `LEA` scale steps that computed
  `10*q` become one `IMUL rdx, rdx, 10` (4 B instead of 7 B).
- **Linux helper `.bss` address**: `LEA rdi, [rip+buf]` (7 B) in
  `flush_stdout` and `out_bytes` becomes `MOV edi, abs32` (5 B) through a new
  `absbss` fixup that resolves `base_address + bss_offset + offset`.

### 53.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**3,407 instructions / 12,463 bytes → 3,215 instructions / 11,548 bytes
(−192 insns, −915 B, −5.64 % instructions, −7.34 % bytes)**. Per program
(instructions/bytes): `memory-pool` 278/1,088 → 237/868 (−41/−220),
`hash-table` 229/885 → 201/744 (−28/−141), `graph-bfs` 193/699 → 170/600
(−23/−99), `ring-buffer` 185/661 → 167/584 (−18/−77), `sort-search` 206/740 →
189/663 (−17/−77), `crc32` 151/520 → 136/456 (−15/−64), `tiny-cpu` 293/1,081 →
278/1,013 (−15/−68), `min-heap` 213/770 → 200/716 (−13/−54), `rle-roundtrip`
212/763 → 199/709 (−13/−54), `rule30` 323/1,162 → 318/1,133 (−5/−29),
`bitset-sieve` 167/578 → 166/570 (−1/−8), `fibonacci` 147/510 → 146/502
(−1/−8), `monte-carlo-pi` 327/1,164 → 326/1,156 (−1/−8), `xoshiro256`
483/1,842 → 482/1,834 (−1/−8). The 11 fixed kernels stay 258 instructions /
914 bytes. Runtime bounds-check sites stay 2 (`graph-bfs` 1, `rle-roundtrip`
1). By piece: the literal-array blob copy is −178 insns / −801 B, the
`print_u64` IMUL is −14 insns / −56 B, and the helper `.bss` address is
−56 B.

The win is in `.text`: `.data` grows 726 → 1,742 B as the packed element
bytes move out of the code, so the total ELF grows 18,622 → 18,702 B
(+80 B, +0.4 %). The published N2 metric is `.text` instructions and bytes.

### 53.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 667 tests OK
  (1 skipped). New tests: `LiteralArrayBlobCopyTests` (4: one blob copy and no
  per-element slot immediates, an all-zero array keeps `REP STOSQ` with no
  blob, the copy computes the right values, the gate-off kernel keeps the
  per-element stores). `NativeConstantEncodingTests` narrows its no-`IMUL`
  assertion from any `48 6b` to the unfolded constant's own `48 6b c0 04`,
  because the `print_u64` helper now contains `48 6b d2 0a`.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over the examples are byte-identical to N2.48 — 51 images, 0 mismatches.
- `python3 scripts/check_docs.py` — OK.

### 53.3 Not claimed

No timing is claimed. Arrays shorter than 3 elements, non-imm32 values, and
arrays with a register-homed element keep the per-element path; a future slice
could skip the blob for 3–4 element arrays if total ELF size mattered. The
two remaining runtime bounds checks (`graph-bfs` `queue[tail]`,
`rle-roundtrip` `decoded[written]`) stay: both need invariants outside the
interval domain. Removing the `max=` loop-counter check for statically bounded
count-up loops is a candidate for N2.50 and is not part of this slice.

## 54. N2.50 — a call-free parameter stays in its ABI register and a proven loop drops its `max=` counter (2026-12-29)

Two independent size trims, both Linux-only (`_make_frame` and the
`_optimize_operands` pass), so Ring3 and kernel emission is byte-identical.

- **A call-free scalar parameter stays in its ABI register**: after
  `_register_locals`, a call-free function's scalar parameter that has no
  register home, is read at least once, and is not coalesced by the leading
  `<let>` takes `ARGUMENT_REGISTERS[index]` (RDI, RSI, ...) as its home when
  that register is in `CALLER_SAVED_HOMES`, is not already a home, is not in
  `scalar_pool`, and is not excluded by the conservative avoids (R8 when the
  body may select, RDI when it declares array or struct slots). The prologue
  skips the `MOV home, ARG` in the coalesced path and the parameter loop, and
  the parameter needs no slot, so some small functions become frameless. A
  call-free function never calls, so nothing clobbers the argument register;
  the scratch allocator and every peephole consult `frame.homes()`, and no
  other binding is assigned that register.
- **A statically bounded count-up loop drops its `max=` counter**:
  `_redundant_loop_counters` proves a `<while test="v < B" max=M>` loop when
  `v` is an unsigned scalar with a compile-time constant entry value `start`
  on every path, the test's right side is a pure constant `B` that reads no
  binding written in the body, `0 <= start <= B <= 2**width-1`,
  `B - start <= M`, and the body writes `v` exactly once as an unconditional
  top-level `v = v + 1` (unsigned, `OverflowRule.NONE`/`UNSIGNED_WRAP`) with
  no `continue` anywhere in the body (a `continue` jumps to the advance
  before the body's own increment; `break`, `return` and `halt` only leave
  the loop early, and a `break` in a nested loop exits only that loop).
  Facts are tracked on straight-line paths, intersected at `if` joins and
  killed by any binding written in a loop, an `input`/`read` result, an
  array `length` binding, or an unknown statement kind (fail closed). A
  proven loop is emitted by `_emit_while` in the unrotated shape (entry test
  at `head`, body, `jmp head`) without the hidden counter init, `cmp`,
  `jae` and `inc` — four instructions per loop — while `_loop_counter_homes`
  is left untouched, so the frame layout and every other instruction stay
  byte-for-byte the same.

### 54.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**3,215 instructions / 11,548 bytes → 3,133 instructions / 11,252 bytes
(−82 insns, −296 B, −2.55 % instructions, −2.56 % bytes)**. The two pieces
are additive (ABI register −34 / −137, loop counter −48 / −159). Per program
(instructions/bytes): `crc32` 136/456 → 131/440 (−5/−16), `fibonacci`
146/502 → 133/466 (−13/−36), `hash-table` 201/744 → 197/729 (−4/−15),
`memory-pool` 237/868 → 233/853 (−4/−15), `min-heap` 200/716 → 196/698
(−4/−18), `monte-carlo-pi` 326/1,156 → 314/1,107 (−12/−49), `ring-buffer`
167/584 → 163/569 (−4/−15), `rle-roundtrip` 199/709 → 195/698 (−4/−11),
`rule30` 318/1,133 → 310/1,098 (−8/−35), `sort-search` 189/663 → 177/626
(−12/−37), `xoshiro256` 482/1,834 → 470/1,785 (−12/−49); `bitset-sieve`,
`graph-bfs` and `tiny-cpu` are unchanged. The 11 fixed kernels go 258
instructions / 914 bytes → 251 / 890 (−7 insns, −24 B; `calls` 33/106 →
27/87, `loop-constants` 21/72 → 20/67, the other nine unchanged). Runtime
bounds-check sites stay 2 (`graph-bfs` 1, `rle-roundtrip` 1); 12 loops drop
their counter (crc32 1, fibonacci 2, hash-table 1, memory-pool 1, min-heap
1, ring-buffer 1, rle-roundtrip 1, rule30 1, sort-search 3).

### 54.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 680 tests OK
  (1 skipped). New tests: `FrameTests::test_a_single_read_parameter_stays_in_its_argument_register`,
  `FrameTests::test_a_three_parameter_function_homes_only_the_first_two`,
  and `RedundantLoopCounterTests` (9: a constant count-up loop is proven, a
  nonzero start fits its remaining iterations, a `max` smaller than the bound
  still caps the loop, a bound written in the body is not proven, an
  irregular increment is not proven, a signed counter is not proven, a
  nested-loop break does not block the outer proof, the proven loop computes
  the right output, the gate-off kernel keeps the `max` counter). Updated:
  `test_function_with_a_stack_value_keeps_its_frame` (both copies, now a
  3-parameter example whose third parameter keeps its slot) and
  `test_a_later_let_keeps_the_parameter_storage` (accepts the ABI-register
  home as the parameter's storage).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over the examples are byte-identical to N2.49 — 51 images, 0 mismatches
  (all 160 corpus keys, including the 109 expected-error keys, hash the
  same).
- `python3 scripts/check_docs.py` — OK.

### 54.3 Not claimed

No timing is claimed. The proof does not cover count-down loops, `<=` tests,
dynamic bounds, non-unit steps, signed counters, or a `continue` in the body
— the remaining 11 `max=` loops stay as they are. The four small held
candidates from the N2.50 investigation (LEA-index fold for `a[i ± k]`,
argument fast path for a proven no-op `ConvertIR`, zero literal straight
into a select arm register, dead zero-init store before a select) are not
part of this slice.

## 55. N2.51 — a loop's own test bounds its `max=` counter (2026-12-29)

N2.50 proved a `<while test="v < B" max=M>` loop's hidden `max=` counter
redundant only when the bound was a constant, the step was exactly `+1` and
the test was `<`. This slice generalizes the same proof to the cases the
loop's own test already bounds: a bound that is an interval, a `<=` test, a
count-down, a non-unit step and a halving descent. Linux-only, as before:
`proven_loop_counters` is built only in the Linux `_optimize_operands` path,
so Ring3 and kernel emission is byte-identical.

- **`_loop_counter_advance` / `_resolve_loop_let`** factor the single
  unconditional top-level write to the counter out of `_loop_counter_step`
  (a conditional write, a `continue`, a nested-loop write or an unknown
  statement kind still refuses). The advance expression may be followed
  through at most four unconditional top-level `<let>`s when the binding has
  exactly one write in the body (`let parent = (i - 1) / 2; set i = parent`).
- **`_loop_counter_step_range`** gives the signed interval of `new - old` when
  the advance is `p + term`, `term + p` or `p - term` and `term`'s range is
  known from facts that exclude every binding the loop body writes, so the
  step is invariant across iterations.
- **`_loop_test_iteration_cap(node, facts, entry)`** now accepts a bound of
  any interval (its upper end for a rising counter, its lower end for a
  falling one), `<=` rising and `>`/`>=` falling, and a step interval:
  rising `ceil((last - low) / step_lo)` with `bound_hi + step_hi` below
  `2**width` so no wrap, falling `ceil(span / dec)` with `lowest >= 1` and
  `dec_hi <= lowest` so no underflow. A non-arithmetic advance (the halving
  `i = (i - 1) / 2`) is simulated with the counter in its entry interval for
  at most 1,024 steps and is proven only while each step's range high end
  strictly shrinks. `_loop_iteration_cap` calls it too, so array-bounds proofs
  inherit the tighter caps.
- **`_proven_array_bounds(..., proven_loop_counters=None)`** adds the loop when
  the derived cap is positive and strictly below the loop's `max=` (strict,
  because with the hidden counter a loop whose cap equals `max` would skip the
  last test evaluation; strict `<` keeps the test's evaluation count, order
  and faults identical) and the test is an unsigned same-width compare on a
  variable. `_emit_while`'s N2.50 branch then emits the loop without the
  hidden counter init, `cmp`, `jae` and `inc` — four instructions per loop —
  leaving the frame layout and every other instruction unchanged.

### 55.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**3,133 instructions / 11,252 bytes → 3,113 instructions / 11,190 bytes
(−20 insns, −62 B, −0.64 % instructions, −0.55 % bytes)**. Five more loops
drop their counter: `bitset-sieve` `m <= limit` (non-unit step `m += p`, cap
62), `min-heap` `i > 0` (halving descent, cap 3) and `size > 0` (count-down,
cap 8), `rle-roundtrip` `r < runs` (interval bound, cap 9) and `sort-search`
`j > 0` (count-down with an entry range, cap 7). Per program (instructions /
bytes): `bitset-sieve` 166/570 → 162/558 (−4/−12), `min-heap` 196/698 →
188/671 (−8/−27), `rle-roundtrip` 195/698 → 191/687 (−4/−11), `sort-search`
177/626 → 173/614 (−4/−12); the other ten are unchanged. Across every
`examples/**` file the pass now proves 22 loops (was 16). The 11 fixed kernels
are unchanged (890 bytes), runtime bounds-check sites stay 2 (`graph-bfs` 1,
`rle-roundtrip` 1), and Ring3/kernel images are byte-identical.

### 55.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 686 tests OK
  (1 skipped). New tests (6): a constant step above one is proven, a `<=` test
  is proven, a count-down loop bounded by its entry range is proven (and a
  `max` too small stays unproven), a halving count-down is proven, a bound
  written in the body or loaded from an array is not proven, and a count-down
  loop computes the right output. Updated: `RedundantLoopCounterTests`
  (`test_an_irregular_increment_is_not_proven` keeps conditional write,
  `continue` and a falling `i - 1` under `<`;
  `test_a_nested_loop_break_does_not_block_the_outer_proof` now proves both
  loops) and the four `_proven_array_bounds` mock lambdas in
  `tests/test_native_proven_bounds.py` accept the new keyword.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over `examples/**` — 23 compiled kernel images byte-identical to N2.50,
  0 mismatches (all 160 corpus keys, including the expected-error keys, hash
  the same).
- `python3 scripts/check_docs.py` — OK.

### 55.3 Not claimed

No timing is claimed. Seven `max=` loops in the 14 algorithms remain
unproven (ceiling −25 / −76): `graph-bfs` `head < tail` and `i < tail` (the
bound is extended in the body), `ring-buffer` `size > 0` (its range is lost in
the first loop's switch), `rle-roundtrip` `j < counts[r]` and `k < written`
(array-content and nested-loop ranges), `sort-search` `lo < hi` (a binary
search whose midpoint rewrites the bound). Signed counters and a `continue`
in the body remain unproven by design. The four small N2.50 held candidates
(LEA-index fold for `a[i ± k]`, no-op `ConvertIR` argument fast path, zero
literal straight into a select arm register, dead zero-init store before a
select) are not part of this slice.


## 56. N2.52 — a read-only literal array stays in `.data` (2026-12-30)

N2.49 copies a fully literal array from its `.data` blob into a frame block
with `REP MOVSB` (and N2.47 skips its zero fill). This slice drops the copy
when the array is only ever read: the blob itself is the array. Linux-only, as
before: the pass runs only when `_optimize_operands` is on, so Ring3 and kernel
emission is byte-identical.

- **`_readonly_literal_arrays(statements, inits)`** starts from the N2.49
  literal-array gate (`_literal_array_initializers`: length ≥ 3, integer
  element type, every slot written once in order with a sign-extended imm32
  literal) and keeps only arrays whose blob is non-zero (an all-zero array has
  no copy to remove and keeps its zero fill). It then walks that body and
  fails closed on the binding if any statement names it outside an
  `ArrayLoadIR.index`: a `VarIR` (call argument, whole-array copy, `length`
  read, anything), a `StoreIR`, `ArraySetFieldIR` or `ArrayFieldIR` (the
  array's own initializer stores are skipped, because the emitter skips them
  once the array is copied). `_static_arrays` (the `.bss` path for arrays
  above `MAX_ARRAY_LENGTH`) is subtracted, so the two layouts can never both
  claim an array. Each body is judged with its own
  `_literal_array_initializers(body)` and the results are unioned, so a
  literal array in one body cannot mark a same-numbered binding in another.
- **Frame**: `_make_frame` skips a read-only array like a static array and
  excludes it from element homes, so its frame block disappears. Its
  `ArrayDeclIR` only registers the `.data` blob (no `REP MOVSB`, no zero fill)
  and the literal element stores are skipped.
- **Loads** read the blob directly: a literal index is `MOV dst, [RIP + disp32]`
  (new `ripdata_linux` fixup, 7 B), a homed index register is
  `MOV dst, [index*8 + abs32]` (new `mov_load_indexed_abs` SIB form with an
  `abs32` fixup and `addend`, 8 B), and a computed index is evaluated into RAX
  exactly as before (same runtime bounds guard where the access is checked and
  not statically proven) and then read with `MOV RAX, [RAX*8 + abs32]`. The
  blob holds the same 64-bit little-endian sign-extended slot words the copy
  produced, and the blob sits at a fixed absolute address in `.data`, so no
  load can fault and every value is the one the frame slot held.

### 56.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**3,113 instructions / 11,190 bytes → 3,054 instructions / 10,918 bytes
(−59 insns, −272 B, −1.89 % instructions, −2.43 % bytes)**. `.data` stays
1,742 B (the blobs already existed since N2.49; only the copies go).
Thirteen read-only literal arrays in nine programs stop being copied and lose
their frame block: `crc32` `data`, `graph-bfs` `edges`, `hash-table` `ops`,
`keys`, `values`, `memory-pool` `ops`, `args`, `values`, `min-heap` `input`,
`ring-buffer` `ops`, `values`, `rle-roundtrip` `input`, `sort-search` `queries`
and `tiny-cpu` `code`. Per program (instructions / bytes): `crc32` 131/440 →
128/427 (−3/−13), `graph-bfs` 170/600 → 166/581 (−4/−19), `hash-table` 197/729
→ 184/669 (−13/−60), `memory-pool` 233/853 → 218/787 (−15/−66), `min-heap`
188/671 → 185/658 (−3/−13), `ring-buffer` 163/569 → 153/522 (−10/−47),
`rle-roundtrip` 191/687 → 188/674 (−3/−13), `sort-search` 173/614 → 169/592
(−4/−22), `tiny-cpu` 278/1,013 → 274/994 (−4/−19); the other five are
unchanged. Runtime bounds-check sites stay 2 (`graph-bfs` 1, `rle-roundtrip`
1). The 11 fixed kernels are unchanged (251 / 890, every `function_bytes`
hash identical), and Ring3/kernel images are byte-identical.

### 56.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 687 tests OK
  (1 skipped). One new test: a read-only literal array is never copied (only
  the `out_bytes` helper keeps `REP MOVSB`, and the blob is present in
  `.data`). Updated `LiteralArrayBlobCopyTests`: the shared `program()` now
  writes one element back by default so the N2.49 copy test still exercises
  the copied path, and the runtime-output test runs both the mutated and the
  read-only variant (both print `1..4`).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over `examples/**` — 51 images, 0 mismatches vs N2.51 (all 160 corpus keys,
  including the expected-error keys, hash the same).
- `python3 scripts/check_docs.py` — OK.

### 56.3 Not claimed

No timing is claimed. Only arrays that are fully literal and never named
outside an element load qualify; an array that is written anywhere, passed to a
call, copied whole, or read for its `length` keeps its frame block and copy. An
all-zero literal array still uses the zero fill. The small N2.50/N2.51 held
candidates (LEA-index fold for `a[i ± k]`, no-op `ConvertIR` argument fast
path, zero literal straight into a select arm register, dead zero-init store
before a select) are not part of this slice.

## 57. N2.53 — four small codegen trims (2026-12-30)

Four independent Linux-only trims held back from the N2.50/N2.51 probes, in one
slice. Each is gated on `_optimize_operands`, so Ring3 and kernel emission is
byte-identical.

- **LEA-index fold for `a[i ± k]` loads** (`_homed_index_fold`). An unguarded
  load whose index is a homed `VarIR` plus or minus a literal 1..1024 names the
  home register as the scaled index directly and folds `k * 8` into the frame
  displacement, dropping the `LEA` that computed the index. Gated on
  `STATIC_IN_RANGE` or an unguarded `RUNTIME_CHECKED`, a frame array (not
  `_static_arrays` and not the read-only literal `.data` path) and a home that
  is not RSP/RBP.
- **No-op u64 → u32 narrowing as a leaf** (`_narrowing_u32_noop`). A
  `ConvertIR` whose source is proven below 2**32 (`id(expr) in _exact_u32`) is
  the identity on its argument, so `_is_leaf` and `_emit_leaf` answer with the
  argument's leaf (no `MOV EAX, EAX` normalisation).
- **Zero literal straight into a select arm register** (`_emit_zero_literal`).
  A literal-zero arm value of a branchless select goes to its parked register
  (RDX or R8 only) as one `XOR r32, r32` instead of `XOR EAX, EAX` + `MOV`.
- **Dead zero-init store before a select** (`_select_overwritten_binding`).
  When both arms of an `<if>`/`<else>` are one `<set>` to the same scalar and
  both values are pure, `_dead_scalar_stores` treats the binding's earlier
  value as dead unless an arm value reads it, so the zero-init store before the
  select is dropped.

### 57.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**3,054 instructions / 10,918 bytes → 3,042 instructions / 10,886 bytes
(−12 insns, −32 B, −0.39 % instructions, −0.29 % bytes)**. `.data` stays
1,742 B. Per program (instructions / bytes): `fibonacci` 133/466 → 131/456
(−2/−10, LEA-index fold), `rule30` 310/1,098 → 301/1,079 (−9/−19, no-op
narrowing + select zero arm + dead zero store), `tiny-cpu` 274/994 → 273/991
(−1/−3, select zero arm + dead zero store); the other eleven are unchanged.
Runtime bounds-check sites stay 2. The 11 fixed kernels are unchanged
(251 / 890, every `function_bytes` hash identical), and Ring3/kernel images are
byte-identical.

### 57.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 691 tests OK
  (1 skipped). Four new tests in `CodegenMicroTrimTests`: the homed-index fold
  and the zero-literal select arm compute the right output at runtime,
  `_select_overwritten_binding` names the shared binding, and
  `_narrowing_u32_noop` accepts only the proven conversions of the `rule30`
  IR.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over `examples/**` — 51 images, 0 mismatches vs N2.52 (all 160 corpus keys,
  including the expected-error keys, hash the same).
- `python3 scripts/check_docs.py` — OK.

### 57.3 Not claimed

No timing is claimed. Only the four shapes above qualify; a load with an index
outside the homed-plus-literal form, a conversion not in `_exact_u32`, a select
arm that is not a literal zero, and a select whose arm values read the binding
keep their existing lowering. The next candidates are the remaining `max=`
loops listed in §55.

## 58. N2.54 — the last `max=` loops are proven from their own bounds (2026-12-30)

§55 left seven `max=` loops unproven in the 14 algorithm programs. This slice
proves all seven, using only static facts the loop already establishes:
append-only tails, a bounded array store, a seeded range fixpoint, array
contents, and a binary-search halving descent. Linux-only as before
(`_optimize_operands`), so Ring3 and kernel emission is byte-identical.

- **A pure loop test may allow `derived == max`** (`_test_is_pure`). When the
  derived iteration cap equals the loop's `max=`, the counter is dropped only
  if the test is fault-free and call-free (Literal/Var/Convert/Unary/Not/
  Compare/BoolOp and division by a constant). The hidden counter evaluates the
  test one extra time when it stops the loop, so only a pure test can be
  proven at equality; `derived < max` stays as before.
- **A runtime-checked array store bounds its index** (`_checked_index_fact`).
  A `store a[idx]` gated on `RUNTIME_CHECKED` faults when `idx` is out of
  range, so after the store `idx` is in `0..len-1`. The fact is used only
  inside the loop-invariant `scan` (not in the general `rewrite` flow, which
  would change the indexed-store encoding with no corpus gain).
- **`_loop_increment_bound` follows array contents.** A counter written as
  `counts[last] = counts[last] + 1` is bounded like a scalar increment; a store
  inside a nested loop is still marked `nested`, and the iterations fallback
  no longer excludes `array_writes`.
- **Seeded ranges for written bindings** (`_loop_invariant_ranges`). The
  initial range of a binding written in the body is widened to the literal
  constants it is compared against inside the body, kept only when the
  fixpoint closes the range.
- **A bound written in the body answers with the loop-head range**
  (`_loop_test_iteration_cap(..., bound_facts=...)`). For an append-only tail
  the head range is computed again *without* the counter's own iteration cap
  (`iterations=None`), so a counter can never justify itself; a tight `max=7`
  test pins this.
- **Binary-search halving** (`_halving_search_cap`, `_halving_midpoint_divisor`).
  `mid = lo + (hi - lo) / k` with `k >= 2`, `lo = mid + 1`, `hi = mid` and no
  `continue` leaves `d = hi - lo` at most
  `max(floor(d / k), d - floor(d / k) - 1)` after one iteration: `floor(d / 2)`
  for `k == 2`, but about `(1 - 1 / k) * d` on the `lo = mid + 1` branch for
  `k >= 3`. The proof simulates that worst-case decrease until `d` reaches 0
  (the original text claimed every `k >= 2` halves; corrected in §91).

### 58.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**3,042 instructions / 10,886 bytes → 3,017 instructions / 10,810 bytes
(−25 insns, −76 B, −0.82 % instructions, −0.70 % bytes)**. Per program
(instructions / bytes): `graph-bfs` 166/581 → 158/559 (−8/−22), `ring-buffer`
153/522 → 149/511 (−4/−11), `rle-roundtrip` 188/674 → 179/643 (−9/−31),
`sort-search` 169/592 → 165/580 (−4/−12); the other ten are unchanged. Every
`max=` loop in the 14 algorithms is now proven (`graph-bfs` 2/2,
`ring-buffer` 2/2, `rle-roundtrip` 4/4, `sort-search` 5/5). `.data` stays
1,742 B, the 11 fixed kernels are unchanged (890 bytes), runtime
bounds-check sites stay 2, and Ring3/kernel images are byte-identical.

### 58.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 696 tests OK
  (1 skipped). `RedundantLoopCounterTests` gains six tests: append-only tail
  proven and a tight `max` not proven, binary-search halving proven and a
  non-halving loop not proven, array-content counter proven, pure-test
  equality allowed and an impure test not allowed, plus a `_test_is_pure`
  unit test; `test_a_bound_written_in_the_body_is_not_proven` now uses
  `tail + 2` (a non-unit increment stays unproven).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over `examples/**` — 0 mismatches vs N2.54 (all 160 corpus keys, including
  the expected-error keys, hash the same).
- `python3 scripts/check_docs.py` — OK.

### 58.3 Not claimed

No timing is claimed. The equality allowance rests on test purity, and the
runtime-checked store fact is applied only after the store and only in the
loop-invariant scan. Signed counters and a `continue` in the body remain
unproven by design. The codegen residual candidates from the parallel probe
(wider `.data` constants, `TEST` folds, direct `break`/`continue` branches,
slot-index literal folds) are not part of this slice.

## 59. N2.55 — a data-word reciprocal, one-TEST masks, direct guard branches and slot-index folds (2026-12-30)

Four independent Linux-only trims, each gated on `_optimize_operands`, so Ring3
and kernel emission is byte-identical.

- **The print helper reads its decimal reciprocal from `.data`**. The digit
  loop's `MUL RCX` becomes `MUL qword [RIP + disp32]` (7 B) on an 8-byte
  `.data` word holding `0xcccccccccccccccd`, instead of `MOVABS RCX, imm64`
  (10 B) plus `MUL RCX` (3 B). This is the one data word a Linux image adds
  (`.data` +8 B per image); the function bodies never reference it, so the
  fixed-kernel `function_bytes` hashes stay identical. Applies to the four
  Linux digit helpers (`print_u64`, `print_u64_raw`, `eprint_u64`,
  `eprint_u64_raw`).
- **A single-bit mask equality and a power-of-two remainder comparison are one
  `TEST`** (`_emit_masked_test`). `(x & mask) == mask` for a single-bit `mask`
  asks the same question as `(x & mask) != 0`, so the comparison becomes
  `TEST r64, imm32` with the condition flipped; an unsigned `x % 2**k`
  compared with zero (or with one when `k == 1`) names the low mask `2**k - 1`
  directly. Previously `MOV RAX, home; AND RAX, imm; CMP RAX, imm` (11 B).
- **An `if` whose body is a bare `break`/`continue` branches true straight to
  the loop edge** (`_emit_guard_jump`). The generic lowering emitted
  `Jcc next; JMP target` around the body's jump; the condition now branches
  directly to the loop's break/continue label.
- **A slot-homed array index plus a literal folds into the load's
  displacement** (`_slot_index_fold`). `MOV RAX, [slot]; DEC/INC RAX;
  MOV RAX, [array + RAX*8]` becomes `MOV RAX, [slot]; MOV RAX, [array +
  RAX*8 + disp]`, extending N2.53's homed-index fold to a slot index. Only an
  unguarded load (`STATIC_IN_RANGE` or a proven `RUNTIME_CHECKED`) whose index
  is `slot ± literal 1..1024` qualifies, and a forwarded slot value is not
  reloaded.

### 59.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**3,017 instructions / 10,810 bytes → 2,974 instructions / 10,690 bytes
(−43 insns, −120 B, −1.43 % instructions, −1.11 % bytes)**. `.data` grows
1,742 → 1,854 B (+112 B: one 8-byte reciprocal word per image). Per program
(instructions / bytes): `bitset-sieve` 162/558 → 160/552, `crc32` 128/427 →
124/417, `fibonacci` 131/456 → 127/447, `graph-bfs` 158/559 → 156/553,
`hash-table` 184/669 → 182/663, `memory-pool` 218/787 → 216/781, `min-heap`
185/658 → 179/639, `monte-carlo-pi` 314/1,107 → 310/1,097, `ring-buffer`
149/511 → 147/505, `rle-roundtrip` 179/643 → 177/637, `rule30` 301/1,079 →
299/1,073, `sort-search` 165/580 → 160/566, `tiny-cpu` 273/991 → 271/985,
`xoshiro256` 470/1,785 → 466/1,775. Every program drops the 6-byte
print-helper reciprocal; the rest is per program: the mask/remainder `TEST` in
`crc32`, `fibonacci`, `monte-carlo-pi` and `xoshiro256`; the direct guard
branch in `min-heap` (3) and `sort-search` (1); the slot-index fold in
`min-heap` (1) and `sort-search` (2). Runtime bounds-check sites stay 2
(`graph-bfs` 1, `rle-roundtrip` 1). The 11 fixed kernels are unchanged
(251 / 890, every `function_bytes` hash identical), and Ring3/kernel images
are byte-identical.

### 59.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 702 tests OK
  (1 skipped). New tests in `CodegenMicroTrimN255Tests` (6): the print helper
  multiplies through a RIP-relative `.data` word and still prints boundary
  values, a single-bit mask equality is one `TEST`, a power-of-two remainder
  comparison is one `TEST`, an `if`/`break` leaves only the loop back-edge as
  an unconditional jump, and the slot-index fold removes the `DEC RAX` from
  `sort-search` and still prints its output. Updated
  `MagicDivisionEncodingTests::test_print_helper_uses_the_decimal_reciprocal`
  to expect `MUL [RIP+disp32]` plus the reciprocal word in `.data`.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over `examples/**` — 0 mismatches vs N2.54 (all 160 corpus keys, including
  the expected-error keys, hash the same).
- `python3 scripts/check_docs.py` — OK.

### 59.3 Not claimed

No timing is claimed. Only the four shapes above qualify. A wide-literal
constant pool for function bodies was rejected: `benchmark_compute.function_bytes`
refuses a data fixup inside the extracted function region, so program code
keeps `MOVABS`. A slot index with a non-literal step, a guarded load, and a
register-homed index keep their existing lowering. The remaining `max=` loops
of §55 stay unproven.

## 60. N2.56 — bottom-tested write loop, rotated indexed `<for>`, and a codegen size combination (2026-12-30)

Thirteen Linux-only trims. Two touch helpers only the Linux target emits
(`write_fd` and the failed-write marker); the rest are IR-level codegen
changes gated on `_optimize_operands`, so Ring3 and kernel emission is
byte-identical.

- **`write_fd` tests its remaining count at the bottom.** The retry loop's
  entry `TEST RDX, RDX; JE` and its unconditional back edge were two extra
  instructions: the `SUB RDX, RAX` already sets ZF, so the loop ends with
  `JNE loop` and a fall-through `RET`. Every caller passes a positive length
  (the buffered flush checks its count, `out_bytes`'s direct path needs
  0x10000, the i64 sign paths write one byte, and the stderr bytes path now
  skips a zero length before the call), so the first syscall is always made
  with a positive count. The failed-write marker is one `MOV qword
  [RIP+disp32], imm32` (11 B) instead of `MOV EAX, 1` plus a register store
  (12 B).
- **An indexed `<for>` with a positive literal count tests its counter at the
  bottom** (`_emit_repeat`). The count is a literal and positive, so the body
  always runs at least once; the head `CMP; JAE` and the tail `JMP` become one
  tail `CMP; JB`. `break` still jumps to the loop end and `continue` to the
  advance label, which is now the `INC; CMP; JB` tail.
- **A leaf array load goes straight into the destination register**
  (`_emit_leaf`, ArrayLoadIR): the homed-index fold, the slot-index fold and a
  slot `VarIR` index load into `dst` directly instead of through RAX.
- **A call-free parameter keeps its own ABI register** (`_make_frame`): when
  another caller-saved home was already given, a parameter that is only read
  stays in RDI/RSI and its prologue copy disappears.
- **A 32-bit unsigned leaf binary needs no `MOV EAX, EAX`**
  (`_u32_canonical_binary`, `_emit_leaf_binary`, `_emit_shift_xor`): only when
  `_exact_u32` / `_keeps_u32_canonical` / `_keeps_constant_form_u32` hold, the
  same tests the general path uses.
- **A slot compare swaps its operands** (`_SWAPPED_CONDITION`,
  `_emit_compare_operands`): `MOV RAX, [slot]; CMP reg, RAX` becomes
  `CMP reg, [slot]` with the condition inverted (EQ/NE unchanged).
- **A literal call argument is a `PUSH imm`** (`_Assembler.push_imm`,
  `_emit_call`) instead of `MOV EAX, imm` plus `PUSH RAX`.
- **`AND`/`OR`/`XOR` already set the flags `TEST reg, reg` would**
  (`_Assembler._last_logic_flags`, `logic_flags_hold`): the following
  `TEST reg, reg` is dropped when the last flag writer is that instruction.
- **A compile-time constant select arm goes straight into its parked
  register** (`_emit_literal_destination`). N2.53 sent a literal zero to RDX or
  R8 as one `XOR r32, r32`; any other constant (a literal or a constant
  subtree folded by `_constant_value`, e.g. `width - 1` with `width = 31`) is
  now its own `MOV r32/r64, imm` instead of the general lowering's copy
  through RAX.
- **The print helpers store the newline at `[rsi]`** (`mov_byte_imm_base`):
  `LEA RSI, [RBP-1]; MOV byte [RBP-1], 10` becomes one `MOV byte [RSI], 10`.
- **An inline call reads a single-use leaf slot argument directly**
  (`_inline_call_frame`) instead of loading it into a scratch register.
- **A compare's left slot is not reloaded by the first body statement**
  (`_compare_left_slot`, `_emit_condition_branch`): a branch on
  `MOV RAX, [slot]; CMP RAX, …` lets the body read the slot from RAX.
- **A 64-bit indexed array compare uses `CMP [mem], imm32`**
  (`_memory_compare`, `cmp_mem_imm_indexed`): only for a statically proven
  (unguarded or STATIC_IN_RANGE) element load with a home, slot or
  home±literal index; 32-bit compares and slot/field compares keep the
  existing path.

### 60.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**2,974 instructions / 10,690 bytes → 2,901 instructions / 10,450 bytes
(−73 insns, −240 B, −2.45 % instructions, −2.25 % bytes)**. `.data` stays
1,854 B. Per program (instructions / bytes): `bitset-sieve` 160/552 →
155/530, `crc32` 124/417 → 120/402, `fibonacci` 127/447 → 125/438,
`graph-bfs` 156/553 → 152/540, `hash-table` 182/663 → 180/655,
`memory-pool` 216/781 → 211/766, `min-heap` 179/639 → 176/626,
`monte-carlo-pi` 310/1,097 → 304/1,073, `ring-buffer` 147/505 → 146/499,
`rle-roundtrip` 177/637 → 176/631, `rule30` 299/1,073 → 284/1,038,
`sort-search` 160/566 → 158/557, `tiny-cpu` 271/985 → 260/954, `xoshiro256`
466/1,775 → 454/1,741. Runtime bounds-check sites stay 2 (`graph-bfs` 1,
`rle-roundtrip` 1). The 11 fixed kernels drop to 258 / 887 (`invariant-prefix`
62 → 59 B from the ABI-register parameter home; the other ten are unchanged),
and Ring3/kernel images are byte-identical.

### 60.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 706 tests OK
  (1 skipped). New `CodegenTrimN256Tests` (4): `write_fd` loops without the
  entry test and stores its marker with one immediate store, an indexed
  `<for>` has only its bottom conditional branch, a constant select arm moves
  straight into its parked register and prints the right values, and a
  zero-length stderr bytes write is skipped. One existing encoding test
  (`test_a_call_free_function_saves_no_register`) now expects the prologue
  without the `MOV home, RDI` copy.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over `examples/**` — 0 mismatches vs N2.55 (all 160 corpus keys, including
  the expected-error keys, hash the same).
- `python3 scripts/check_docs.py` — OK.

### 60.3 Not claimed

No timing is claimed. Only an indexed `<for>` with a literal positive count
rotates; a zero count keeps the head-tested path, and an unindexed `<repeat>`
keeps its countdown. A select arm that is not a compile-time constant keeps
the general path. The u32 leaf binary and the 64-bit memory compare stay on
the general path whenever their existing exactness or range proofs do not
hold. The two remaining runtime bounds-check sites (`graph-bfs` `queue[tail]`
and `rle-roundtrip` `decoded[written]`) stay: bounding their indices needs a
relational invariant (each vertex is enqueued once; the run counts sum to the
input length) that the range domain does not track.

## 61. N2.57 — consecutive literal equality chains as a range test, a 32-bit buffered count and loop-if constant folding (2026-12-30)

Five Linux-only trims, all behind `_optimize_operands`, so Ring3 and kernel
images are unchanged except where noted (the loop-if fold also reaches the
fixed kernels).

- **A consecutive equality chain is one unsigned range test**
  (`_range_chain`, `_emit_range_chain_branch`, hooked into
  `_emit_condition_branch`'s `BoolOpIR` branch). `x == a or x == b or ...`
  (at least three operands, one variable binding, distinct `imm32` literals
  that form one consecutive interval) becomes
  `LEA RAX, [x - low]; CMP RAX, high - low; JBE`, and the AND-NE form
  `x != a and ...` becomes the same test with the opposite condition.
  `unsigned(x - low) <= high - low` holds for every 64-bit bit pattern,
  including wraparound, and every operand is a side-effect-free leaf compare,
  so the short-circuit order is not observable. `rule30`'s
  `pattern == 1 or ... or 4` and `memory-pool`'s `op == 2 or 3 or 4` use it.
- **`flush_stdout` loads its buffered count as 32 bits**
  (`_Assembler.mov_load_rip_bss32`): the count never exceeds
  `IO_BUFFER_BYTES` (0x10000), so `MOV ESI, [RIP+disp32]` (6 B, zero-extending)
  replaces the 7-byte 64-bit load. The 64-bit store stays.
- **`out_bytes` adds count and length with one LEA**
  (`_Assembler.cmp_rax_imm32`, the 6-byte `CMP RAX, imm32` accumulator form):
  `MOV EAX, 0x10000; SUB RAX, R8; CMP RSI, RAX; JBE` becomes
  `LEA RAX, [R8 + RSI]; CMP RAX, 0x10000; JBE`. `cmp_ri32` keeps its ModRM
  encoding because encoding tests assert it. The LEA leaves no carry, so this
  relies on the count being at most 0x10000 and the length at most 0x10000:
  every `out_bytes` caller passes a literal length, `print_u64`/`print_i64`
  (at most 21 B) or a `print_bytes` count that is bounded by its capacity.
- **A loop-if test folds constants from the loop's known values**
  (`_propagate_loop_constants` now rewrites `IfIR.test` through
  `_rewrite_test_constants` / `_substitute_arithmetic_constants`): only
  variables inside an arithmetic operand are substituted, so a bare variable
  compare keeps its register home and a masked test `(v & mask) == c` keeps
  its `TEST reg, imm` shape. `rule30`'s `col == width - 1` becomes
  `CMP R12, 30` and `u64(decay)` folds into `ADD -3`.
- **An unread scalar let is not stored** (`_dead_scalar_stores`,
  `read_anywhere`): a `LetIR`/`SetIR` whose binding is read nowhere in the
  function and whose value is discardable is removed even across a loop or
  branch boundary. The read scan covers the statement expression fields
  (`value`, `index`, `test`, `length`, `count`, `arg`, `buffer`) plus
  `RepeatIR.index`, and an unknown `ExprIR` reads its whole universe
  (fail-closed).

### 61.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**2,901 instructions / 10,450 bytes → 2,875 instructions / 10,380 bytes
(−26 insns, −70 B, −0.90 % instructions, −0.67 % bytes)**. `.data` stays
1,854 B. Per program (instructions / bytes): `bitset-sieve` 155/530 →
154/528, `crc32` 120/402 → 119/400, `fibonacci` 125/438 → 124/436,
`graph-bfs` 152/540 → 151/538, `hash-table` 180/655 → 179/653,
`memory-pool` 211/766 → 208/757, `min-heap` 176/626 → 175/624,
`monte-carlo-pi` 304/1,073 → 303/1,071, `ring-buffer` 146/499 → 145/497,
`rle-roundtrip` 176/631 → 175/629, `rule30` 284/1,038 → 273/1,001,
`sort-search` 158/557 → 157/555, `tiny-cpu` 260/954 → 259/952, `xoshiro256`
454/1,741 → 453/1,739. Runtime bounds-check sites stay 2 (`graph-bfs` 1,
`rle-roundtrip` 1). The 11 fixed kernels drop to 256 / 879 (`loop-constants`
67 → 59 B from the loop-if fold and the removed unread `bias` store; the other
ten are unchanged), and Ring3/kernel images are byte-identical (0 mismatches
over the 160 corpus keys).

### 61.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 714 tests OK
  (1 skipped). New `RangeChainAndHelperTrimN257Tests` (8): the OR-EQ and
  AND-NE chains become one conditional branch with the LEA/CMP range test, a
  non-consecutive chain keeps one compare per operand, the range test matches
  at its boundaries (0, 1, 4, 5 and 2^64−1), `flush_stdout` starts with the
  32-bit count load, `out_bytes` uses the LEA plus `CMP RAX, 0x10000`, a
  loop-if condition folds `width - 1` to an immediate and drops the `width`
  store, and an unread scalar let leaves no store.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over `examples/**` — 0 mismatches vs N2.56 (all 160 corpus keys).
- `python3 scripts/check_docs.py` — OK (23 documents).

### 61.3 Not claimed

No timing is claimed. A chain of fewer than three operands, mixed operators,
different bindings, non-literal or non-`imm32` operands, and non-consecutive
literals keep the existing compare-per-operand path. The LEA capacity check
assumes the buffered count and the write length are at most `IO_BUFFER_BYTES`;
a future caller passing an arbitrary 64-bit length would need the subtract
form back. The 32-bit count load assumes the count stays at most 0x10000. The
loop-if fold skips masked tests, and the unread-let rule is limited to
discardable scalar values in the same function.

## 62. N2.58 — bare constant bounds fold into loop tests, provably-entered count-up `<while>` loops test at the bottom, and one-LEA buffer addressing (2026-12-30)

Three Linux-only trims, each gated on `_optimize_operands`, so Ring3 and
kernel emission is byte-identical.

- **A bare loop-invariant constant folds into a test compare**
  (`_substitute_test_operand`, `_rewrite_test_constants`,
  `_propagate_loop_constants`). N2.57 folded constants only inside an
  arithmetic operand of a loop-if test; a direct `v < length` bound stayed a
  slot compare. A bare `VarIR` operand whose binding is a known constant that
  encodes as a signed `imm32` is now substituted too, and `<while test=...>`
  itself is rewritten with the same facts (the loop's own writes are already
  filtered out of the fact set by `scan`, so only loop-invariant bindings
  qualify). `i < length` becomes `CMP R12, 9` and, when nothing else reads
  `length`, its store disappears. Masked equality `(v & mask) == c` still
  keeps its `TEST` shape, and non-`imm32` constants keep the variable operand.
- **A provably-entered count-up `<while v < B max=M>` tests at the bottom**
  (`_redundant_loop_counters` now returns `(proven, entered)`; `_emit_while`).
  N2.50/N2.54 already proved the `max=` counter redundant for an unsigned
  `v < B` loop with a constant entry value, a constant bound, no `continue`
  and a single unconditional `v = v + 1`. When `start < B` the first test is
  known true as well, so the loop is emitted as body then
  `CMP; Jcc head` instead of the head `CMP; Jcc end` plus the unconditional
  `JMP head` at the bottom: one instruction and one 2-byte jump fewer per
  loop, with the same number of test evaluations. `start == B` (zero trips)
  and any loop with `continue` keep the head-tested shape. `break`, `return`
  and `halt` leave exactly as before.
- **`out_bytes` adds the buffered count to the buffer address with one LEA**
  (`_Assembler.lea_bss_base`): `MOV EDI, addr` (5 B) plus `ADD RDI, R8`
  (3 B) becomes `LEA RDI, [R8 + addr32]` (7 B), using the existing absolute
  `.bss` fixup (`absbss`) in the displacement. Applies once per Linux image
  (all 14 algorithm programs and 11 compute programs).

### 62.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**2,875 instructions / 10,380 bytes → 2,829 instructions / 10,254 bytes
(−46 insns, −126 B, −1.60 % instructions, −1.21 % bytes)**. `.data` stays
1,854 B. Per program (instructions / bytes): `bitset-sieve` 154/528 →
152/528, `crc32` 119/400 → 115/389, `fibonacci` 124/436 → 121/431,
`graph-bfs` 151/538 → 150/537, `hash-table` 179/653 → 175/639, `memory-pool`
208/757 → 204/743, `min-heap` 175/624 → 171/613, `monte-carlo-pi` 303/1,071
→ 302/1,070, `ring-buffer` 145/497 → 141/483, `rle-roundtrip` 175/629 →
171/618, `rule30` 273/1,001 → 267/978, `sort-search` 157/555 → 151/540,
`tiny-cpu` 259/952 → 257/947, `xoshiro256` 453/1,739 → 452/1,738. Whole
images of the 11 compute programs: **1,169 instructions / 3,959 bytes →
1,158 / 3,948 (−11 insns, −11 B)** from the `out_bytes` LEA alone; their fixed
`function_bytes` kernels stay **256 / 879** and `.data` stays 88 B / 1,854 B
total. Ring3 and kernel images are byte-identical (0 mismatches over the 160
corpus keys).

### 62.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 721 tests OK
  (1 skipped). New `LoopTestFoldAndRotateN258Tests` (7): a while bound folds
  to `CMP R12, 37` with no imm32 store and still prints 666, an if test inside
  a `<for>` folds a bare bound to `CMP RBX, 5` and prints 6, a provably
  entered count-up loop emits only its bottom conditional branch (no `JMP`),
  a zero-trip loop and a `continue` loop keep the head test and print 0 and 1,
  `out_bytes` contains the `LEA RDI, [R8 + disp32]` form and no `ADD RDI, R8`,
  and a gate-off kernel records no proven/entered loop. Four existing shape
  tests were updated for the new shape: the while-fusion fixture now uses a
  zero-trip loop, the loop back-edge test expects zero `JMP`s, and the two
  register-vs-slot compare tests keep a runtime `<input>` bound so they still
  exercise the slot-leaf path.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py` — PASS (857 cases).
- `python3 scripts/test_native_frame_order.py` — PASS (200 cases).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over `examples/**` — 0 mismatches vs N2.57 (all 160 corpus keys, including
  the expected-error keys).
- `python3 scripts/check_docs.py` — OK (23 documents).
- `python3 -m unittest discover -s tests` — the 515 failures/errors from the
  missing sanitizer spec files in this environment are identical to the
  unmodified `main` baseline (same test names, 0 new).

### 62.3 Not claimed

No timing is claimed. The rotation applies only to unsigned `<` count-up
loops that `_redundant_loop_counters` proves and whose entry value is
strictly below the bound; `<=` loops (e.g. `bitset-sieve`'s `m <= limit`),
loops with `continue`, and loops whose bound or counter is not a compile-time
constant keep the existing shape. The bare-constant fold only affects test
comparisons and only for signed-`imm32` values; masked tests and array
indices are untouched. The `out_bytes` LEA still assumes the buffered count is
at most `IO_BUFFER_BYTES` (0x10000) and that the absolute 32-bit `.bss`
address fits with `R8` as the SIB-free base.

## 63. N2.59 — direct bytes addressing, nested-repeat rotation, in-place set and tiny loop unroll (2026-12-30)

Four Linux-only trims (PR #447), each gated on `_optimize_operands`, so Ring3
and kernel emission is byte-identical.

- **A bytes load or store names `[rbp + index + disp]` itself**
  (`_scaled_frame_operand`, `movzx_load_indexed_disp`,
  `mov_byte_store_indexed_disp`; `_byte_rex` gains the REX.X bit for the index).
  A register-indexed byte access previously built the element address with
  `LEA RAX/RCX, [rbp + index + disp]` and then dereferenced it; the load
  (`MOVZX r32, byte [rbp + index + disp]`, `dst == index` allowed) and the
  store (`MOV byte [rbp + index + disp], r8`) use one SIB memory operand when
  the index is a register operand and the access is unguarded, and in the
  general path after the index is evaluated (RAX for the load, RCX after the
  push/pop for the store). The bytes RMW form `text[i] = text[i] - imm` keeps
  its `LEA` plus `alu8_mem_imm`.
- **A counted `<while>` inside a positive `<repeat>` is classified**
  (`_redundant_loop_counters`, RepeatIR scan). A repeat body is scanned once
  with only the facts that survive each iteration: a `count <= 0` repeat is
  skipped, the repeat's own index fact is dropped, a binding written by the
  body loses its pre-repeat constant for every repeat with `count > 1` (both
  before and after the in-body scan), and a constant `<let>` at the head of
  the body is still seen by the in-body scan. A provably-entered `max=`
  counted `<while>` inside a repeat therefore gets the N2.58 bottom-tested
  rotation and the N2.59 unroll below.
- **`x = x op <expression>` updates the home in place**
  (`_emit_scalar_update`, the `"eval"` form). When the planned chain has no
  earlier step and `op` is `+ - & | ^`, the right side is evaluated into RAX
  with any RAX-forwarding fact intact (e.g. a `<for>` index just stored), then
  `ADD`/`SUB`/`AND`/`OR`/`XOR dst, RAX` applies it to the home, removing the
  trailing `MOV home, RAX` (a 4-byte `LEA r13, [rax+r13]` becomes a 3-byte
  `ADD r13, rax`). A slot-homed destination keeps its memory-destination or
  load/apply/store form.
- **A tiny branch-free counted loop body unrolls 4× or 2×** (`unroll_factor`
  in `_redundant_loop_counters`, `_unrolled_loops` in `_emit_while`). For a
  provably-entered counted `<while>` (one with `max=` at this slice) whose body
  is only `LetIR`/`SetIR`/`StoreIR` statements of estimated cost at most 12
  (one per statement plus one per expression node), the body is emitted 4
  times when the trip count is `>= 16` and divisible by 4, otherwise 2 times
  when it is `>= 8` and divisible by 2. The increment stays inside every
  copy, so one bottom `CMP` and `JB` serve each group of copies. Any other
  statement kind, a body over the cost cap, or a non-divisible trip count
  keeps the single copy.

### 63.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**2,829 instructions / 10,254 bytes → 2,829 instructions / 10,252 bytes
(−0 insns, −2 B, −0.02 % bytes)** from the in-place `ADD`: `bitset-sieve`
152/528 → 152/527 and `fibonacci` 121/431 → 121/430; the other twelve are
unchanged. `.data` stays 1,854 B, runtime bounds-check sites stay 2
(`graph-bfs` 1, `rle-roundtrip` 1), and the 11 fixed compute kernels stay
256 instructions / 879 bytes (`function_bytes`, every hash identical).

Compute workloads (`benchmarks/compute/`): `stream` function 135 → 171 B
(whole image 121 insns / 414 B → 129 / 450 B; static function disassembly
37 insns with 1 `jmp` → 42 insns, 0 `jmp`; the unrolled copies duplicate the
sum loop); `dyn-array` 184 → 183 B (whole image 141/502 → 141/501; loads
11 → 10, memory operands 14 → 13). `array` (91 B), `mix` (89 B) and every
other compute workload are unchanged. Ring3 and kernel images are
byte-identical (0 mismatches over the 160 corpus keys at this commit).

The PR #447 measurement (`benchmarks/compute/measure.py --workload stream`,
50,000 calls, 9 trials, local host): direct wall median 135.058 → 125.053 ms
(−7.4 %), dynamic instructions per call ~75.8k → ~37.9k (−50 %), inner sum
loop 8 → 3.5 instructions per byte; gcc/g++/rustc references 60.9/60.2/69.8
→ 62.1/60.8/70.5 ms (noise, unchanged code). Sanity checks: `dyn-array`
11.018 → 10.839 ms, `array` 3.818 → 3.732 ms, `mix` 9.765 → 9.709 ms.

### 63.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 727 tests OK
  (1 skipped). New `BytesStreamAndTinyLoopUnrollN259Tests` (6): the scaled
  frame byte load/store encodings (REX.X for R8/R12, compact and long
  displacements, `dst == index`); the stream loop rotates, unrolls 4× and
  adds straight into its accumulator home (updated to the §64 SSE2 plan
  later); a tiny counted `<while>` inside a repeat rotates and unrolls 4×
  and prints 8,064; a reset-counter repeat gets the factor-2 unroll (112); a
  counter declared outside the repeat is not assumed to restart (6); and a
  non-divisible trip count of 37 is not unrolled (666).
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py --cases 600 --seed 20261214` and
  `--seed 20261215` — PASS (434 / 430 compared programs matched the C
  backend).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over `examples/**` — 0 mismatches vs N2.58 (all 160 corpus keys, including
  the expected-error keys, hash the same).
- `python3 scripts/check_docs.py` — OK (23 documents).

### 63.3 Not claimed

The wall times are PR #447's single local measurement, not a cross-host or CI
timing claim. Only the shapes named above qualify: a bytes access with a
non-register index keeps the general path, `text[i] - imm` keeps its `LEA`, a
non-positive repeat gets no inner classification, and unrolling applies only
to a provably-entered `max=` loop whose body stays under the cost cap and
whose trip count divides exactly. The remaining gap to gcc (~62 ms) was the
loop-carried accumulator/induction dependency chain (about one cycle per
byte); scalar `gcc -O2 -fno-tree-vectorize` measured ~124 ms on the same
kernel, and closing the rest needed SIMD vectorization (§64).

## 64. N2.60 — baseline SSE2 16-byte byte-sum reduction for counted bytes loops (2026-12-30)

One Linux-only vectorization (PR #452), behind the existing
`_optimize_operands` gate: `_simd_byte_sums` is empty for Ring3, kernel and
gate-off codegen, so Ring3 and kernel emission is byte-identical.

- **The plan** (`_Sse2BytesSum`, `bytes_sum_plan`, `for_bytes_sum_plan` in
  `_redundant_loop_counters`). A counted `<while test="k &lt; B">` (with or
  without `max=`) or an indexed `<for>` gets an SSE2 plan when its body is
  exactly `acc = acc + buf[k]` followed by `k = k + 1` (in that order; for
  `<for>`, the single statement `acc = acc + buf[j]`), and: `count >= 16`;
  `start >= 0`; the index is a `u64` binding; `acc` is a distinct 64-bit
  integer binding (u64 or i64); the add is fault-free (`FaultRule.NONE`) with
  unchecked or wrapping overflow; one operand is `acc` (either order) and the
  other is an `ArrayLoadIR` of a fixed-length local `<bytes>` buffer
  (optionally through an identity/reinterpret/zero-extend/sign-extend
  `ConvertIR`, e.g. `s + i64(buf[k])`); the load is a bounds-proven, unguarded
  `RUNTIME_CHECKED` load whose index is the loop's index binding; and
  `start + count <= buffer.length`. A bounded `<while>` is still gated by the
  `max=` bound check; an unbounded `<while>` is now considered too and gets
  the plan without rotation or scalar unrolling. The plan supersedes scalar
  rotation and unrolling for that loop.
- **The vector loop** (`_emit_sse2_byte_sum_vector`). Baseline x86-64 SSE2
  only: `PXOR XMM0, XMM0` (zero for `PSADBW`) and `PXOR XMM1, XMM1` (two
  64-bit lane sums); per 16 bytes `MOVDQU XMM2, [rbp + index + disp]` (one
  SIB operand off RBP, unaligned), `PSADBW XMM2, XMM0` (two 16-bit sums of
  8 bytes per 64-bit lane), `PADDQ XMM1, XMM2`, `ADD index, 16`,
  `CMP index, vector_end`, `JB head`; then the horizontal add `MOVQ RAX,
  XMM1`, `PSRLDQ XMM1, 8`, `MOVQ RCX, XMM1`, `ADD RAX, RCX`, and one
  `ADD acc, RAX` (a memory slot when the accumulator is slot-homed). Six
  instructions per 16 bytes (MOVDQU, PSADBW, PADDQ, ADD, CMP, JB); no AVX or
  SSE4 opcode map (`0F 38` / `0F 3A`) is emitted, and XMM0–2 are
  caller-saved with no helper touching XMM.
- **The scalar tail**. `full = count // 16 * 16` elements are summed by the
  vector loop. For a `<while>`, the remaining 1..15 elements run the
  original body in a bottom-tested scalar loop and the index ends at
  `start + count` (a slot-homed index is carried in RDX across the vector
  loop, since RAX/RCX/RDX are never language homes); a multiple of 16 emits
  no tail. For an indexed `<for>`, the remaining elements are emitted one by
  one with the same visible index values and the scalar exit value
  (`first + count - 1` in a slot, or the counter's count in an alias home);
  a register alias home only occurs when `first == 0`, and a nonzero `from`
  keeps the index in a slot.
- **The assembler encoders** (`_Assembler`): `pxor_xmm` (`66 0F EF /r`),
  `movdqu_load_indexed` (`F3 0F 6F /r` with `[rbp + index + disp]`, rejects
  RSP), `psadbw_xmm` (`66 0F F6 /r`), `paddq_xmm` (`66 0F D4 /r`),
  `psrldq_xmm` (`66 0F 73 /3 ib`, count 0..15) and `movq_gpr_xmm` (`66 REX.W
  0F 7E /r`). `XMM0`, `XMM1`, `XMM2` are the only XMM registers named.
- **Exactness**. The body has no store, the load is bounds-proven and the
  buffer is a local stack block, so nothing can alias or observe memory; the
  vector total is at most `255 * count` with `count <= length <= 65536`
  (`MAX_BYTES_LENGTH`), so no lane wraps and the single 64-bit add into the
  accumulator equals the per-byte wrapping adds for unsigned and
  two's-complement signed accumulators alike.

### 64.1 Size (fixed kernels and the 14-program corpus)

`.text` bytes over the 14 algorithm programs in `examples/algorithms/`:
**2,829 instructions / 10,252 bytes → 2,829 instructions / 10,252 bytes
(unchanged)** — no algorithm program has a qualifying bytes-sum loop.
`.data` stays 1,854 B, runtime bounds-check sites stay 2 (`graph-bfs` 1,
`rle-roundtrip` 1), the 11 fixed compute kernels stay 256 instructions /
879 bytes (`function_bytes`, every hash identical), and their 11 whole
images stay 1,158 instructions / 3,948 B.

Compute `stream` kernel: function 171 → 162 B; whole image 129 insns /
450 B → 125 / 441 B; static function disassembly 42 → 41 instructions, loads
8 → 5 (one `MOVDQU` replaces the four unrolled byte loads), memory operands
10 → 7, stack operands 11 → 8, jcc 3, jmp 0. Every other compute workload and
backend is identical (only `stream` direct changed).

The PR #452 measurement (`benchmarks/compute/measure.py --workload stream`,
50,000 calls, 9 trials, local host): direct wall median 121.825 → 32.589 ms
(−73.2 %, 3.74× faster, 1.80× faster than gcc 58.629 ms), dynamic
instructions per call ~37.9k → ~12.4k (−67 %), inner sum loop 3.5 → 0.375
instructions per byte (6 per 16 bytes); gcc/g++/rustc references
60.3/59.6/68.9 → 58.6/58.9/67.9 ms (their code unchanged).

### 64.2 Correctness evidence

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — 739 tests OK
  (1 skipped). New `tests/test_native_sse2_bytes.py` (12 tests,
  `Sse2ByteSumN260Tests`): the exact encodings of the six SSE2 encoders and
  the two rejection cases; plan detection for `<while>`, swapped operands,
  an i64 cast, an unbounded `<while>`, a nonzero start and an indexed `<for>`
  from zero or with an offset; non-qualifying loops stay scalar (15 or fewer
  elements, reverse statement order, u32 accumulator, extra statement,
  buffer store, `break`, `continue`, unproven bounds, a bytes parameter, the
  wrong index, a short `<for>`); Ring3 and kernel codegen have no plan;
  real-process output matches the Python oracle at lengths 1, 15, 16,
  17, 31, 32, 33, 1023, 1024 and 1025; nonzero start and partial window;
  `<for>` from zero and with an offset; nonzero accumulator and unsigned /
  signed i64 wrapping; unbounded `<while>` with swapped operands; a buffer
  changed between repeat passes is read fresh; the slot-resident index and
  accumulator path; and `stream` emits the SSE2 loop with no `0F 38` /
  `0F 3A` opcode map. The two N2.59 stream assertions in
  `tests/test_native_perf_n2.py` were updated for the superseded scalar
  unroll.
- `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS.
- `python3 scripts/test_native_fuzz.py --cases 600 --seed 20261214` and
  `--seed 20261215` — PASS (434 / 430 compared programs matched the C
  backend).
- Ring3 and kernel images: `compile_user_source` and `compile_kernel_source`
  over `examples/**` — 0 mismatches vs N2.59 (all 162 corpus keys; one new
  example added keys since N2.59, every shared key hashes the same).
- `python3 scripts/check_docs.py` — OK (23 documents).

### 64.3 Not claimed

The wall times are PR #452's single local measurement, not a cross-host or CI
timing claim. Only the canonical sum shape qualifies: a loop with any other
statement or order, a u32 accumulator, a bytes parameter or non-local
buffer, a non-unit increment, a `<=` test, a load not already proven in
bounds, or a count below 16 keeps the scalar path. There is no runtime length
check beyond the compile-time plan, no multi-accumulator unroll, and no
SSE4/AVX path. Other compute workloads, the 14 algorithm programs and every
Ring3/kernel image are unchanged.

## 65. N2.61 — inline pure let-temporary helpers and drop unreachable inlined functions (2026-12-30)

Two Linux-only changes (PR #458), behind the existing `_optimize_operands`
gate, so Ring3 and kernel emission is byte-identical.

- **Single-read pure `<let>` temporaries inline** (`_small_inline_expression`).
  A callee body of zero or more scalar `<let>` bindings followed by the single
  `<return>` now qualifies when every local's value is a pure expression and
  the binding is read exactly once in a later value or in the returned
  expression. Each local value is substituted into the returned expression (so
  no work is duplicated) before the existing 12-node non-faulting whitelist
  checks the expanded tree. A local read zero or two-plus times, a faulting
  value (division, checked access, call), or a non-`<let>` statement still
  falls back to a normal call. Actual arguments are still evaluated once in
  source order.
- **Unreachable function elimination** (`_live_language_functions`). A call
  site is inlined exactly when `_inline_call_frame` accepts it (callee in
  `inline_functions`, arity matches, every argument expression call-free).
  Walking reachable calls from the program entry, a function with no remaining
  non-inlined call site — either fully inlined or never called — is not
  emitted on Linux. A function with any non-inlined call site (a call-bearing
  argument, >4 parameters, recursion, or a larger body) keeps its standalone
  copy and is still called normally.

### 65.1 Size and timing (compute kernels, Linux image and algorithm corpus)

`noninline` and `calls` before vs after (local `benchmarks/compute/measure.py`,
50,000 calls, `taskset -c 0`, ABBA, 21 trials/block x 2 blocks = 42
samples/backend/side):

| workload | metric | before | after |
| --- | --- | ---: | ---: |
| noninline | direct wall median (IQR) | 3.815 ms (0.212) | **3.351 ms (0.232), -12.2%** |
| noninline | gcc / g++ / rustc median | 3.318 / 3.822 / 3.839 ms | 3.346 / 3.905 / 3.912 ms (reference code unchanged) |
| noninline | direct function bytes / instructions | 82 B / 30 | **63 B / 21** (-23.2% B, -30% insns) |
| noninline | direct stack operands / calls | 4 / 1 | **0 / 0** |
| noninline | checksum (oracle parity) | 14315735986755901996 | 14315735986755901996 |
| calls | direct wall median (IQR) | 3.360 ms (0.109) | 3.276 ms (0.127), within reference drift |
| calls | gcc / g++ / rustc median | 3.340 / 3.340 / 3.336 ms | 3.287 / 3.295 / 3.289 ms |
| calls | direct function bytes / instructions | 87 B / 27 | **63 B / 21** (-27.6% B, -22.2% insns) |
| calls | checksum | 14315735986755901996 | 14315735986755901996 |

`noninline` closed the gap to the generated-C `gcc` reference: direct/gcc was
3.815/3.318 = 1.150 before and 3.351/3.346 = 1.001 after, while the inlined
reference code (`g++`, `rustc`) is unchanged. Both workloads now compile to
the same 63-byte, 21-instruction inlined `mix` (sha256 prefix
`bb81e7f89916`); `noninline`'s helper is inlined, and the now-dead standalone
`step` copies disappear.

Only `calls` and `noninline` changed in `scripts/bench_disasm.py` static
counts; the other 12 of the 14 compute workloads have byte-identical direct
function bytes (sha256 prefixes match), so their timing deltas are shared-host
noise. All 14 workloads produced identical checksums before and after and
matched the independent Python oracle on every trial. Whole Linux image
`.text` size (all examples/algorithms): **10,252 -> 10,032 B (-220 B)**:
`monte-carlo-pi` 1,070 -> 974, `rule30` 978 -> 950, `xoshiro256` 1,738 ->
1,642 (their fully inlined-only helpers are no longer emitted). All 14
compute images: 5,251 -> 5,208 B (-43 B).

### 65.2 Correctness evidence

- New `tests/test_native_inline_locals.py` (17 tests): single-use let
  substitution, chained lets, rejection of multiple-read/unused/faulting/call/
  non-let bodies, the 12-node expansion budget, loop execution against the
  Python oracle, an inlined-and-dropped helper, a partially inlined helper
  kept, a >4-parameter helper kept, an uncalled function dropped, a
  non-inlined call keeping caller and callee, recursion kept, Ring3/kernel
  keeping every function, and faulting arguments still running in source
  order.
- Fixtures in `tests/test_native_backend.py`,
  `tests/test_native_frameless_return.py`, `tests/test_native_perf_n2.py` and
  `tests/test_native_small_inline.py` updated so the shapes they deliberately
  test stay non-inlined / reflect the new unreachable-function drop.
- `python3 -m unittest discover -s tests -p 'test_native_*.py'` — 756 tests OK
  (1 skipped).
- `tests.test_benchmark_compute` + `tests.test_benchmark_disasm` — 11 tests OK;
  `tests.test_target_parity` — 31 tests OK;
  `python3 -m unittest discover -s scripts -p 'test_*.py'` — 93 tests OK.
- `python3 scripts/test_native_linux.py` — `ALL NATIVE PROOFS PASS`.
- `python3 scripts/test_native_fuzz.py --cases 600 --seed 20261214` and
  `--seed 20261215` — PASS (434 / 430 compared programs matched the C backend).

### 65.3 Not claimed

The wall times are PR #458's single local measurement on one shared host, not a
cross-host or CI timing claim. Only a pure single-read `<let>` chain under the
12-node budget inlines; a multiple-read, unused or faulting local, a
call-bearing argument, >4 parameters, recursion or a larger body keeps a normal
call. Only a function with no remaining non-inlined call site is dropped on
Linux; Ring3 and kernel emission keeps every function unchanged.

## 66. N2.62 — home loop-body and branch-body scalar lets in leftover registers (2026-12-30)

Two Linux-only changes (PR #464), behind the existing `_optimize_operands` /
`register_locals` gate, so Ring3 and kernel emission is byte-identical.

- **`_nested_let_homes`** (`compiler/native_x86.py`). `_register_locals` only
  allocates top-level declarations, so every loop- or branch-body scalar always
  lived in a stack slot (a load per read and a store per iteration) even when a
  pool register stayed unused. The new pass runs in `_make_frame` after
  top-level scalars, array elements, loop counters, pooled constants and array
  views are placed, and chooses only registers none of them took (`occupied`),
  so every existing allocation stays exactly as it was.
  - Statements are numbered in pre-order; a nested binding's weighted read
    interval starts at its declaration and ends at the last read/write.
    Intervals are coloured among the nested bindings in weighted-read order, so
    logically disjoint blocks (e.g. the two arms of an `<if>`) reuse one
    leftover register.
  - A binding declared before a loop and reached inside it is extended to the
    loop's last position (back edge), so a later declaration in the same body
    that would be linearly disjoint cannot share its register. A binding
    declared inside the loop body is re-created each iteration and keeps its
    within-iteration interval.
  - Bindings with fewer than two weighted reads, bodies with no leftover
    register, Ring3/kernel (`register_locals=False`) and non-scalar types keep
    their slots unchanged.
- **Shift-by-zero / overshift on a memory-homed scalar** (`_emit_scalar_update`
  slot branch). A literal `<< 0` / `>> 0` used to call `mem_shift_imm(slot, op,
  0)`, which rejects counts outside `1..63` (`NativeBackendError: invalid
  immediate shift count`). The slot path now treats 0 as a no-op and `>= 64` as
  clearing the slot, matching the existing register-home branch and the
  generated-C backend.

### 66.1 Size (compute kernels, algorithm corpus and whole Linux corpus)

Compute kernels (`scripts/bench_disasm.py`, exact extracted function bytes):
only `local-cse` and `dyn-array` changed; the other 12 workloads are
byte-for-byte identical (sha256 prefixes match), so their timing cannot differ.

| workload | bytes | instructions | stack operands | oracle parity |
| --- | ---: | ---: | ---: | --- |
| local-cse | 63 -> **47** (-16) | 20 -> **15** (-5) | 7 -> **0** | identical checksum |
| dyn-array | 183 -> **177** (-6) | 47 -> **46** (-1) | 12 -> **9** | identical checksum |

`local-cse` now has no frame at all (`frame.size == 0`, frameless leaf); both
loop-body lets (`a`, `b`) are in leftover caller-saved registers `R10`/`R11`
while `v` stays `R8` and the counter `R9`. `dyn-array`'s nested `t` moves to
`R11` (no store/2 loads per iteration).

14 algorithm programs (`.text`) before -> after: total **2,618 -> 2,573
instructions, 10,032 -> 9,832 bytes (-45 insns, -200 B), stack refs 646 -> 574
(-72)**. Changed: `bitset-sieve` 527 -> 510 (-17), `graph-bfs` 537 -> 525
(-12), `hash-table` 639 -> 608 (-31), `min-heap` 613 -> 579 (-34),
`sort-search` 540 -> 502 (-38), `tiny-cpu` 947 -> 879 (-68); the other eight
are unchanged (`crc32` 389, `fibonacci` 430, `memory-pool` 743,
`monte-carlo-pi` 974, `ring-buffer` 483, `rle-roundtrip` 618, `rule30` 950,
`xoshiro256` 1,642). All 14 algorithm programs produce byte-identical stdout
(rc 0, sha256 match) before vs after.

Whole Linux corpus (`examples/**`, 81 sources: 63 Linux-compiled): Linux
`.text` total **39,054 -> 38,828 B (-226 B)**; `.data` unchanged for every
program. 12 programs shrink: the six algorithm programs above plus
`primes-input` 1,433 -> 1,430, `primes-list` 1,419 -> 1,416,
`quicksort-input` 2,093 -> 2,090, `read-arg-upper` 598 -> 593,
`read-line-words-upper` 946 -> 939, `scoped-functions-kernel` 400 -> 395
(-26 B total). Ring3 HKEX: 29 compiled images, **0 changed**. Kernel object: 23
compiled images, **0 changed**.

Wall time is unchanged within noise (this host hides the removed
store-forwarding chain; this slice is a code-size win, not a timing claim):
`local-cse` direct 3.803 -> 3.869 ms (IQR 0.101 -> 0.125), gcc 3.796 -> 3.847,
direct/gcc 1.002 -> 1.006; `dyn-array` 11.244 -> 11.535 ms (IQR 0.431 ->
0.407), gcc 11.672 -> 11.974, ratio 0.963 both sides
(`benchmarks/compute/measure.py --calls 50000 --trials 21 --workload <w>`,
`taskset -c 0`, ABBA x2 = 42 samples/backend/side; reference backends drifted
+1.3 %/+2.6 % in the same blocks).

### 66.2 Correctness evidence

- New `tests/test_native_nested_let_homes.py` (12 tests): leftover-register
  homing, no-leftover slot retention, disjoint branch arms sharing one
  register, overlapping nested lets getting different registers, back-edge
  extension preventing unsafe sharing, single-read nested slot retention,
  `register_locals` off leaving slots, `local-cse` frame removal/47 B bytes,
  `dyn-array` homing/177 B, and real-process oracle parity for a nested-let
  loop, `local-cse` and `dyn-array`.
- New regression `test_memory_homed_shift_by_zero_and_overshift` in
  `tests/test_native_register_updates.py`: forces a memory-homed scalar, runs
  `<< 0`, `>> 0`, `<< 5`, `<< 64`, `>> 64`, `| 8`, `>> 63` and compares the
  exact stdout against the expected values.
- Updated four existing tests for the intended nested-home behavior:
  `tests/test_native_backend.py` (nested `inner` now takes leftover `R14`),
  `tests/test_native_frame_layout.py` (fixture's scalar slot moved to a
  once-read top-level `tail`), `tests/test_native_perf_n2.py` (`j`
  destination-form LEA now targets `R12`).
- `python3 -m unittest discover -s tests -p 'test_native_*.py'` — **769 tests OK
  (1 skipped)**; `python3 scripts/test_native_linux.py` — `ALL NATIVE PROOFS
  PASS`; `tests.test_target_parity` — 31 OK; algorithm/benchmark suites — 94
  tests OK (1 skipped).
- `python3 scripts/test_native_fuzz.py --cases 600 --seed 20261214` /
  `20261215` — PASS (434 / 430 compared programs matched the C backend).
- **Post-merge fuzz re-verification at this commit (`7d9067a`)** — five seeds ×
  1,000 cases: `202612301` (the earlier `w << 0`-detecting seed) plus
  `202612306`–`202612309` — **5,000 / 5,000 programs compared, 0 refused, 824
  runtime faults agreed by both backends (183 / 147 / 153 / 170 / 171), 0
  mismatches, 5/5 PASS** on gcc 11.2.1 / Linux x86-64, with
  `scripts/test_native_linux.py` `ALL NATIVE PROOFS PASS`. Coverage totals:
  `selected` 3,654, `lea` 3,336, `bits` 2,427, `shift_xor` 716,
  `caller_saved` 4,868, `frameless` 2,089, `coalesced` 3,882,
  `entry_frameless` 2,818.
- `python3 scripts/check_docs.py` — OK (23 documents).

### 66.3 Not claimed

This is a code-size slice: wall time is unchanged within noise on the single
shared host measured, and no general throughput claim is made. Only nested
scalar bindings with at least two weighted reads in a body that has an unused
register are homed; slots stay for everything else, non-scalar bindings and
Ring3/kernel codegen. The fuzz re-verification is one local 5,000-program run
on the merged `7d9067a` commit, not a CI step then (since PR #547 the
`full-validation` lane runs a 200-case fuzz step, [VALIDATION.md](VALIDATION.md)).

## 67. N2.63 — name MOVABS-only literals through .data words in entry and helpers (2026-12-31)

One Linux-only change (PR #470), behind the existing `_optimize_operands` gate,
so Ring3 and kernel emission is byte-identical. A 64-bit literal whose only
immediate form is the ten-byte `MOVABS` — below `-2**31` or at/above `2**32` —
is now a RIP-relative `.data` memory operand in Linux entry and runtime-helper
code instead of a ten-byte immediate load.

- **New encoders** (`_Assembler`): `alu_r64_rip(opcode, dst, data, addend=0)`
  for the `r64, r/m64` direction `03/0B/23/2B/33/3B` (7 B), and
  `imul_r64_rip(dst, data, addend=0)` (`REX.W 0F AF /r`, 8 B), both using the
  existing `_rip_operand` `ripdata_linux` fixup and the pooled `.data` word of
  `_wide_const` (N2.55).
- **Selection rule** (`_rip_literal`): a value in `0 .. 2**32-1` already has
  the 5/6-byte `MOV r32, imm32` and `-2**31 .. 2**31-1` the 7-byte `C7 /0`;
  the RIP-relative word is 7 B for a load or ALU/CMP memory operand and 8 B
  for IMUL, so only literals whose immediate form is the 10-byte `MOVABS`
  convert. A register-homed pooled constant still wins over memory (3–4 B
  register operand).
- **Where it applies** (`_CodeGen`): literal loads into any register or RAX
  (`_emit_leaf`, `_emit_expr`, `_emit_literal_destination`), leaf ALU/MUL
  operands (`_apply_leaf_op`), scalar-update `"literal"` steps
  (`_emit_scalar_update`), general binary operands including the commutative
  swap and both comparison paths (`_emit_binary`, `_emit_compare_operands`),
  entry constant-home prologue loads (`_emit_constant_homes`), and the input
  helper's `UINT64_MAX // 10` check plus the i64 `signed_check` range bounds
  (each arm compares in place; the CMP flags survive the JMP to the shared
  Jcc).
- **Function bodies keep MOVABS** (`_allow_rip_literal`):
  `benchmark_compute.function_bytes` extracts a language function region
  alone and refuses any data fixup inside it (the constraint recorded in
  N2.55). `_function_region` is true only while `_emit_function` runs, so a
  `<function>` body emits `MOVABS` unchanged while `<main>` entry code and
  runtime helpers may name the `.data` word. Inlined pure helpers emitted
  inside the entry follow the entry rule.

### 67.1 Size (compute kernels, algorithm corpus and whole Linux corpus)

The 14 compute kernels (`scripts/bench_disasm.py`) are identical for every
backend and metric before and after — direct function bytes `mix` 89,
`branch` 56, `array` 91, `calls` 63, `compound` 91, `phases` 215,
`dead-stores` 36, `loop-constants` 59, `invariant-prefix` 59, `local-cse` 47,
`constant-branch` 33, `dyn-array` 177, `noninline` 63, `stream` 162 — and
`benchmark_compute.function_bytes` accepts all 14.

14 algorithm programs (`.text`) before -> after: only four changed.

| program | bytes | instructions | stack refs |
| --- | ---: | ---: | ---: |
| memory-pool | 743 -> **740** (-3) | 185 -> 185 | 52 -> 52 |
| monte-carlo-pi | 974 -> **950** (-24) | 260 -> **256** (-4) | 65 -> 65 |
| rule30 | 950 -> **944** (-6) | 246 -> 246 | 50 -> 50 |
| xoshiro256 | 1,642 -> **1,618** (-24) | 395 -> **391** (-4) | 117 -> 117 |
| **TOTAL (14 programs)** | **9,832 -> 9,775 (-57)** | **2,573 -> 2,565 (-8)** | **574 -> 574 (0)** |

The other ten are unchanged: `bitset-sieve` 510, `crc32` 389, `fibonacci`
430, `graph-bfs` 525, `hash-table` 608, `min-heap` 579, `ring-buffer` 483,
`rle-roundtrip` 618, `sort-search` 502, `tiny-cpu` 879. All 14 algorithm
programs produce byte-identical stdout/stderr and exit status before vs after
(sha256 match). The eight remaining `movabs` in `xoshiro256`/`monte-carlo-pi`
are inside the `splitmix64_mix` and `popcount64` function bodies, which keep
`MOVABS` by the rule above. `xoshiro256` loses its four
`MOVABS RCX, 0x9e3779b97f4a7c15` + `ADD` pairs for `sm` (4 × 6 B) and
`monte-carlo-pi` its four for `seed`/`sm`; `rule30` and `memory-pool` load
their pooled loop constants (inlined `lcg_step`, the `2305843009213693951`
bound) with a 7-byte `MOV r,[RIP]` instead of a 10-byte `MOVABS`.

Whole Linux corpus (`examples/**`, 81 sources: 63 compile on Linux): `.text`
total **38,828 -> 38,594 B (-234 B)**, 18 programs shrink, none grows; `.data`
total **4,121 -> 4,393 B (+272 B)** — one 8-byte word per distinct pooled
literal (e.g. `xoshiro256` +8, `input-ok-flag` +24, `primes-input` +24). The
`.text`/`.data` trade is reported separately: `.text` shrinks for every
changed program. Per program (`.text` before -> after): `memory-pool`
743 -> 740, `monte-carlo-pi` 974 -> 950, `rule30` 950 -> 944, `xoshiro256`
1,642 -> 1,618, `division-kernel` 666 -> 660, `human-agent-hello` 300 -> 297,
`human-agent-program` 306 -> 303, `input-ok-flag` 2,281 -> 2,236,
`math-kernel` 345 -> 342, `primes-input` 1,430 -> 1,406, `primes-list`
1,416 -> 1,392, `quicksort-input` 2,090 -> 2,069, `signed-bits-kernel`
702 -> 696, `sort-input` 2,023 -> 2,002, `u32-kernel` 445 -> 442,
`user-programs/html-i64-report` 425 -> 416, `user-programs/html-tcc-stress`
361 -> 358, `user-programs/html-u64-report` 321 -> 315.

Ring3 HKEX: **0 changed** across all `examples/**` keys
(`compile_user_source`); kernel object: **0 changed**
(`compile_kernel_source`).

### 67.2 Correctness evidence

- New `tests/test_native_wide_literal_memory.py` (12 tests): boundary
  selection (`-2**31-1`, `2**32`, `2**63`, `2**64-1` qualify; `-2**31`, `-1`,
  `0`, `2**31`, `2**32-1` stay immediate) and exact `mov_ri` length; exact
  `alu_r64_rip` bytes for `03/0B/23/2B/33/3B` with and without REX,
  `imul_r64_rip`, `mov_load_rip_data`, and the resolved RIP displacement;
  entry `add`/`xor` reuse one `.data` word with no MOVABS; u64/i64 mul/sub
  wrap against Python; unsigned and signed comparisons at both boundaries
  (runtime-loaded values, so constant folding cannot hide them); entry
  constant-home loaded from `.data` once; function body keeps MOVABS and adds
  no data word; input helper `i64`/`u64` bounds compare through `.data` words
  and still exit 67 `OUT_OF_RANGE` on both ends; Ring3 and kernel keep MOVABS
  and `_allow_rip_literal` is false for them.
- Updated `tests/test_native_perf_n2.py`
  (`SlotLiteralStoreTests::test_a_literal_that_does_not_fit_imm32_keeps_the_general_path`
  now expects the pooled `.data` word and no `48 b8` MOVABS) and
  `tests/test_native_register_updates.py`
  (`test_inlined_wide_literal_uses_caller_constant_pool` expects one
  `mov_load_rip_data` home load in the entry).
- `python3 -m unittest discover -s tests -p 'test_native_*.py'` — **787 tests
  OK (1 skipped)**; `python3 scripts/test_native_linux.py` — `ALL NATIVE
  PROOFS PASS`.
- `python3 scripts/test_native_fuzz.py --cases 600 --seed 20261214` and
  `--seed 20261215` — PASS (600 cases each, every compared program matched
  the C backend), plus `--cases 100 --seed 20261216` PASS.
- Dependent modules `tests.test_target_parity`, `test_algorithm_examples`,
  `test_benchmark_compute`, `test_benchmark_disasm`, `test_benchmark_linux`,
  `test_benchmark_native`, `test_bitset_rle_examples`,
  `test_graph_heap_examples`, `test_system_structure_examples`,
  `test_tiny_cpu_example`, `test_bytes_type`, `test_bytes_ref_params`,
  `test_codegen_comparison_safety`, `test_compiler_semantics`,
  `test_string_literals`, `test_stdlib_text`, `test_dx_features`,
  `test_dx_wave2`, `test_read_text`, `test_read_arg`, `test_recursion` — **315
  tests OK**.
- `python3 scripts/check_docs.py` — OK (23 documents);
  `scripts/agent_feature_map.py validate` — 48 features;
  `scripts/roadmap.py --check` — valid.

### 67.3 Not claimed

This is a code-size slice: there is no timing claim. Only literals whose
immediate form is the ten-byte `MOVABS` convert, only on the Linux
`_optimize_operands` path, only outside `<function>` bodies; `.data` grows by
one 8-byte word per distinct pooled literal. Ring3 and kernel images are
byte-identical.

## 68. N2.64 — compact small immediate moves and print digit step (2026-12-31)

One Linux-only change (PR #476), behind the existing `_compact_immediates`
gate, so Ring3 and kernel emission is byte-identical. Two independent pieces:
a small immediate move uses `PUSH imm8; POP r64`, and the decimal print
helpers shorten their per-digit step.

- **Small immediate moves** (`_compact_immediates`, Linux only): an immediate
  in `-128..127` is materialised with `PUSH imm8; POP r64` (3 B for a low
  register, 4 B with REX) instead of `MOV r32, imm32` (5/6 B) for
  non-negative values or `REX.W C7 /0` (7 B) for negative ones. `PUSH imm8`
  sign-extends to 64 bits, so the negative range loads the same 64-bit value
  the `C7` form did; both `PUSH` and `POP` leave the flags untouched, exactly
  like `MOV`. `RSP` is never the destination (the stack pointer is what the
  pair moves). A 32-bit move (`bits=32`) of a negative value keeps its
  zero-extending `MOV` form because `PUSH` would sign-extend. Values outside
  `-128..127` keep their existing forms (`MOV r32, imm32` for `0..2**32-1`,
  `C7` for wider negatives, `MOVABS`/`.data` word for MOVABS-only literals
  from N2.63). The assembler's `push_imm`/`pop` encoders are reused; Ring3 and
  kernel assemblers are created without the gate and their images stay
  byte-identical.
- **Decimal print helper digit step**: `print_u64`, `print_u64_raw`,
  `eprint_u64` and `eprint_u64_raw` keep the original digit in RCX and compute
  `x + (-10*q) + '0'` with one `IMUL rdx, rdx, -10` and one
  `LEA rcx, [rcx+rdx+0x30]` (plus `MOV [rsi], cl`), replacing the R9
  `IMUL 10` + `SUB` + `ADD` + `MOV [rsi], r9b` sequence: 2 B and 1 instruction
  shorter per digit.

### 68.1 Size (compute kernels, algorithm corpus and whole Linux corpus)

14 algorithm programs (`.text`) before -> after.

| program | bytes | instructions | stack refs |
| --- | ---: | ---: | ---: |
| bitset-sieve | 510 -> **497** (-13) | 148 -> 152 (+4) | 19 -> 19 |
| crc32 | 389 -> **378** (-11) | 113 -> 116 (+3) | 13 -> 13 |
| fibonacci | 430 -> **411** (-19) | 119 -> 126 (+7) | 17 -> 17 |
| graph-bfs | 525 -> **504** (-21) | 142 -> 150 (+8) | 21 -> 21 |
| hash-table | 608 -> **589** (-19) | 155 -> 162 (+7) | 38 -> 38 |
| memory-pool | 740 -> **723** (-17) | 185 -> 191 (+6) | 52 -> 52 |
| min-heap | 579 -> **566** (-13) | 149 -> 153 (+4) | 38 -> 38 |
| monte-carlo-pi | 950 -> **925** (-25) | 256 -> 266 (+10) | 65 -> 65 |
| ring-buffer | 483 -> **472** (-11) | 135 -> 138 (+3) | 23 -> 23 |
| rle-roundtrip | 618 -> **593** (-25) | 158 -> 168 (+10) | 29 -> 29 |
| rule30 | 944 -> **903** (-41) | 246 -> 264 (+18) | 50 -> 50 |
| sort-search | 502 -> **487** (-15) | 142 -> 147 (+5) | 35 -> 35 |
| tiny-cpu | 879 -> **862** (-17) | 226 -> 232 (+6) | 57 -> 57 |
| xoshiro256 | 1,618 -> **1,571** (-47) | 391 -> 412 (+21) | 117 -> 117 |
| **TOTAL (14 programs)** | **9,775 -> 9,481 (-294)** | **2,565 -> 2,677 (+112)** | **574 -> 574 (0)** |

All 14 algorithm programs keep identical stdout/stderr and exit status
before vs after (sha256 match). Static instruction count rises by 112 because
each compact immediate is two instructions (`PUSH` + `POP`) instead of one;
`.text` is 294 B smaller. Process-launch timings on the 14 algorithms are
unchanged within noise (medians ~60–100 ms, launch dominated).

Whole Linux corpus (`examples/**`, 63 Linux-compiled programs): `.text`
total **38,594 -> 37,101 B (-1,493 B)**, 63/63 programs smaller, 0 larger;
`.data` **4,393 B unchanged**. Largest reductions: `examples/input-ok-flag.html`
2,236 -> 2,173 (-63), `examples/quicksort-input.html` 2,069 -> 2,008 (-61),
`examples/sort-input.html` 2,002 -> 1,949 (-53), `examples/primes-input.html`
1,406 -> 1,357 (-49), `examples/primes-list.html` 1,392 -> 1,343 (-49),
`examples/algorithms/xoshiro256.html` 1,618 -> 1,571 (-47),
`examples/read-line-words-upper.html` 939 -> 894 (-45),
`examples/switch-structs-kernel.html` 742 -> 699 (-43),
`examples/algorithms/rule30.html` 944 -> 903 (-41),
`examples/elseif-kernel.html` 494 -> 455 (-39),
`examples/signed-bits-kernel.html` 696 -> 659 (-37),
`examples/division-kernel.html` 660 -> 624 (-36),
`examples/read-lines-count.html` 728 -> 693 (-35),
`examples/user-programs/html-struct-report.html` 545 -> 510 (-35),
`examples/read-arg-upper.html` 593 -> 559 (-34).

14 compute kernels (`benchmark_compute.function_bytes`): all 14 extractable
(no data fixup introduced; stack-only change) and smaller, total
**1,241 -> 1,195 B (-46 B)**: `mix` 89 -> 87, `branch` 56 -> 54, `array`
91 -> 89, `calls` 63 -> 61, `compound` 91 -> 89, `phases` 215 -> 199,
`dead-stores` 36 -> 34, `loop-constants` 59 -> 55, `invariant-prefix` 59 -> 57,
`local-cse` 47 -> 45, `constant-branch` 33 -> 31, `dyn-array` 177 -> 173,
`noninline` 63 -> 61, `stream` 162 -> 160.

Ring3 HKEX and kernel objects: **0 changed** — all 81 example keys (including
error keys) hash-identical to baseline for `user` and `kernel` targets.

### 68.2 Correctness evidence

- New `tests/test_native_small_immediates.py` (15 tests): the `-128..127`
  boundaries, low/high registers, `bits=32`, `RSP` exclusion, the non-compact
  assembler, Ring3/kernel byte invariance, the print digit encodings, and
  execution parity for unsigned/signed boundaries.
- Updated `tests/test_native_backend.py`,
  `tests/test_native_branch_relaxation.py`, `tests/test_native_literal_array.py`,
  `tests/test_native_nested_let_homes.py` and `tests/test_native_perf_n2.py`
  for the new encodings and the push/pop pair.
- `python3 -m pytest -q tests/test_native_*.py` — **810 tests OK (1 skipped)**;
  `python3 scripts/test_native_linux.py` — `ALL NATIVE PROOFS PASS`.
- `python3 scripts/test_native_fuzz.py --cases 600 --seed 20261214` and
  `--seed 20261215` — PASS (every compared program matched the C backend,
  including 138/133 agreed runtime faults).
- Dependent modules `tests.test_target_parity`, `test_algorithm_examples`,
  `test_benchmark_compute`, `test_benchmark_disasm`, `test_benchmark_native`,
  `test_tiny_cpu_example`, `test_bitset_rle_examples`,
  `test_graph_heap_examples`, `test_system_structure_examples` — **80 tests
  OK (3 skipped)**.
- GitHub CI (`Validate prototype` run `52794228873`): full compiler, kernel and
  site validation success; CodeQL (4 languages) + gate, Change scope, Agent
  standards integrity, Dependency review, Gitleaks all success.

### 68.3 Not claimed

This is a code-size slice: there is no timing claim; process-launch timings are
unchanged within noise and static instruction count rises by 112. Only
immediates in `-128..127` on the Linux `_compact_immediates` path convert;
`bits=32` negative moves, `RSP` destinations and out-of-range values keep
their existing forms. Ring3 and kernel images are byte-identical. The
QEMU Ring3 opt-in test was skipped in the local sandbox.

## 69. N2.65 — byte-width TEST, PUSH/POP slot stores, digit XCHG and shared input failure tails (2026-12-31)

Linux-only change (PR #481), behind the existing `_compact_immediates` gate so
Ring3 and kernel emission is byte-identical. Five independent pieces:

- **Byte-width TEST for masks in 0..255** (`_emit_masked_test` and the Linux
  `<input>` parser): `TEST r/m64, imm32` with a mask in `0..255` becomes
  `TEST r/m8, imm8` (`A8 imm8` for `RAX`, 2 B; 4 B for a high register,
  instead of 7 B `F7 /0 imm32`). The mask has no bit above bit 7, so ZF answers
  the same `(operand & mask) == 0` question; SF/PF describe the 8-bit result,
  and every caller reads only ZF through `JE`/`JNE`. Masks outside `0..255`
  (or negative) keep the 64-bit form.
- **Small literal slot stores** (`mov_store_imm32`): a value in `-128..127` is
  pushed (sign-extended to 64 bits) and popped straight into the frame slot:
  `PUSH imm8; POP qword [rbp+disp]` — 5 B for a disp8 slot instead of the
  8-byte `REX.W C7 /0` form, 8 B instead of 11 B for a disp32 slot. `POP
  r/m64` is 64-bit by default in long mode (no REX), restores RSP, and neither
  instruction touches the flags. The pushed word sits at `[rsp-8]`, below the
  allocated frame, so the POP never overlaps the slot it writes.
- **Small BSS marker store and 32-bit error-flag load**:
  `mov_store_rip_bss_imm32(1, BSS_STDOUT_ERROR)` in `write_fd`'s failed-write
  path is `PUSH 1; POP qword [RIP+disp32]` (8 B instead of 11 B), and the entry
  exit path loads that word with `mov_load_rip_bss32` (6 B instead of 7 B). The
  word is only ever the qword 0 (zero `.bss`) or 1, so the low 32-bit load is
  the same value.
- **Print digit step accumulator XCHG**: `print_u64`, `print_u64_raw`,
  `eprint_u64` and `eprint_u64_raw` swap the quotient into RAX with the 2-byte
  accumulator form `XCHG RAX, RDX` (`REX.W 92`) and multiply from RAX
  (`IMUL rdx, rax, -10`), one byte shorter per digit than `MOV rax, rdx` (3 B)
  + `IMUL rdx, rdx, -10`. `xchg_rr` now encodes any RAX pair in the 2-byte
  form; other pairs keep `87 /r`.
- **Shared `<input>` failure tails**: the Linux `input_stdin`/`input_arg` parser
  emitted a 22-byte failure block (nonfatal return or fatal helper call + `UD2`)
  inline at every failure site. Each distinct fault helper now gets one stub at
  the end of the function and every site jumps to it (branch relaxation shrinks
  the jump when within rel8). The stub starts with a load and a `TEST`, so no
  flag or register from the site is read before it is written.

### 69.1 Size (compute kernels, algorithm corpus and whole Linux corpus)

14 algorithm programs (`.text`) before -> after.

| program | bytes | instructions | stack refs |
| --- | ---: | ---: | ---: |
| bitset-sieve | 497 -> **479** (-18) | 152 -> 154 (+2) | 19 -> 19 |
| crc32 | 378 -> **370** (-8) | 116 -> 117 (+1) | 13 -> 13 |
| fibonacci | 411 -> **400** (-11) | 126 -> 128 (+2) | 17 -> 17 |
| graph-bfs | 504 -> **494** (-10) | 150 -> 151 (+1) | 21 -> 21 |
| hash-table | 589 -> **572** (-17) | 162 -> 167 (+5) | 38 -> 38 |
| memory-pool | 723 -> **709** (-14) | 191 -> 195 (+4) | 52 -> 52 |
| min-heap | 732 -> **727** (-5) | 193 -> 194 (+1) | 38 -> 38 |
| monte-carlo-pi | 925 -> **910** (-15) | 266 -> 269 (+3) | 65 -> 65 |
| ring-buffer | 472 -> **458** (-14) | 138 -> 142 (+4) | 23 -> 23 |
| rle-roundtrip | 593 -> **585** (-8) | 168 -> 170 (+2) | 29 -> 29 |
| rule30 | 903 -> **892** (-11) | 264 -> 266 (+2) | 50 -> 50 |
| sort-search | 568 -> **563** (-5) | 169 -> 170 (+1) | 35 -> 35 |
| tiny-cpu | 862 -> **828** (-34) | 232 -> 241 (+9) | 57 -> 57 |
| xoshiro256 | 1,571 -> **1,548** (-23) | 412 -> 418 (+6) | 117 -> 117 |
| **TOTAL (14 programs)** | **9,728 -> 9,535 (-193)** | **2,739 -> 2,782 (+43)** | **574 -> 574 (0)** |

All 14 algorithm programs keep identical stdout/stderr and exit status before
vs after (sha256 match). Static instruction count rises by 43 because each
small slot store is two instructions (`PUSH` + `POP`) instead of one; `.text`
is 193 B smaller. No timing measurement is claimed (code-size slice).

Whole Linux corpus (`examples/**`, 63 Linux-compiled programs): `.text` total
**37,348 -> 35,828 B (-1,520 B, -4.07%)**, 63/63 programs smaller, 0 larger;
`.data` **4,431 B unchanged**. Largest reductions:
`examples/input-ok-flag.html` 2,173 -> 1,817 (-356),
`examples/primes-input.html` 1,357 -> 1,167 (-190),
`examples/primes-list.html` 1,343 -> 1,153 (-190),
`examples/quicksort-input.html` 2,008 -> 1,834 (-174),
`examples/sort-input.html` 1,949 -> 1,775 (-174),
`examples/algorithms/tiny-cpu.html` 862 -> 828 (-34),
`examples/algorithms/xoshiro256.html` 1,571 -> 1,548 (-23),
`examples/algorithms/bitset-sieve.html` 497 -> 479 (-18),
`examples/algorithms/hash-table.html` 589 -> 572 (-17),
`examples/read-line-words-upper.html` 894 -> 878 (-16),
`examples/algorithms/monte-carlo-pi.html` 925 -> 910 (-15),
`examples/algorithms/memory-pool.html` 723 -> 709 (-14),
`examples/algorithms/ring-buffer.html` 472 -> 458 (-14),
`examples/block-locals.html` 433 -> 419 (-14),
`examples/algorithms/fibonacci.html` 411 -> 400 (-11).

14 compute kernels (`benchmark_compute.function_bytes`): all 14 extractable
(no data fixup introduced; stack/i32 changes only), total
**1,195 -> 1,183 B (-12 B)**: `mix` 87 (0), `branch` 54 -> 51 (-3), `array`
89 (0), `calls` 61 (0), `compound` 89 -> 80 (-9), `phases` 199 (0),
`dead-stores` 34 (0), `loop-constants` 55 (0), `invariant-prefix` 57 (0),
`local-cse` 45 (0), `constant-branch` 31 (0), `dyn-array` 173 (0),
`noninline` 61 (0), `stream` 160 (0).

Ring3 HKEX and kernel objects: **0 changed** — all 81 example keys (including
error keys) hash-identical to baseline for `user` and `kernel` targets.

### 69.2 Correctness evidence

- New `tests/test_native_n265_encodings.py` (16 tests, 14 subtests): byte-TEST
  boundaries (`0..255`, `RAX`/low/high/REX registers, non-compact assembler),
  `PUSH imm8; POP [rbp+disp]` and `POP [RIP+disp32]` encodings and wide
  fallbacks, accumulator XCHG forms, Linux-vs-Ring3/kernel invariance, plus
  execution parity for high-bit masks against a Python model, small/wide slot
  store round trips, `/dev/full` failed-write exit status 1, and fatal/nonfatal
  `<input>` paths (exit 67 + stderr marker; `ok="flag"` returns without
  exiting).
- Updated `tests/test_native_literal_array.py`, `tests/test_native_perf_n2.py`,
  `tests/test_native_small_immediates.py` and `tests/test_native_x86_n29.py`
  for the new encodings.
- `python3 -m pytest -q tests/test_native_*.py` — **844 passed, 1 skipped,
  1,795 subtests passed** (the skip is the QEMU Ring3 opt-in).
  `python3 scripts/test_native_linux.py` — **ALL NATIVE PROOFS PASS** (48 PASS
  lines, including all input examples).
  `python3 scripts/test_native_fuzz.py --cases 600 --seed 20261214` and
  `--seed 20261215` — **both PASS** (138 / 133 agreed runtime faults, every
  compared program matched the C backend).
- Dependent modules (`test_target_parity` with node on PATH,
  `test_algorithm_examples`, `test_benchmark_compute`, `test_benchmark_disasm`,
  `test_benchmark_native`, `test_tiny_cpu_example`, `test_bitset_rle_examples`,
  `test_graph_heap_examples`, `test_system_structure_examples`) — **passed**
  (target parity 44 passed, 3 skipped; benchmark/example modules 71 passed,
  8 skipped).
- Full `tests/` run in the sandbox: 2,201 passed, 17 skipped, 6,538 subtests
  passed; the only 4 failures are `test_kernel_heap.py` /
  `test_kernel_heap_vm.py` C-backend ASan runs hitting the sandbox memory
  limit, unrelated to the native backend.
- GitHub CI (`Validate prototype` run
  [52808118824](https://github.com/Eun-si123/html-kernel-os/actions/runs/52808118824),
  12m54s): **Full compiler, kernel, and site validation | success**, **test |
  success**; CodeQL (gate + actions / python / javascript-typescript / c-cpp),
  Agent standards integrity, Change scope, Dependency review and Gitleaks all
  success.

### 69.3 Not claimed

This is a code-size slice: there is no timing claim, and static instruction
count rises by 43. Only masks in `0..255` (byte-width `TEST`) and slot values
in `-128..127` (`PUSH`/`POP` store) take the new forms on the Linux
`_compact_immediates` path; out-of-range values keep their existing forms.
Ring3 and kernel images are byte-identical. The QEMU Ring3 opt-in test was
skipped in the local sandbox. A pre-existing store RCX-clobber miscompilation
found by the round-4 fuzzer (#482: seed `202612338` case `760`) was still open
at this snapshot and is not addressed by #481 (fixed later by PR #488, N2.66,
`b8c3c49`).

## 70. N2.67 — loop-head test bounds, in-place BSS count add and loop counter INC/DEC (2026-12-31)

Linux-only change behind the existing `_optimize_operands` gate (the range
facts stay inside the Linux-only range analysis), so Ring3 and kernel emission
is byte-identical. One range-analysis extension and three small codegen trims:

- **Loop-head test range facts** (`_head_test_facts`, `_expr_read_bindings`):
  at a loop head the loop test now also contributes its range fact for a
  binding the loop writes, as long as the other side of the test reads no
  binding the loop writes. Previously only relational facts (`a < b` → diff)
  were added at the head, and `_test_range_facts` was precomputed for
  `stable` (loop-invariant) bindings only, so a loop's own counter never got a
  head range from its test. Now `while i > 0` with the counter range `i ∈ (0,8)`
  gives `i ∈ (1,8)` through `_lower_bound_fact` (which needs an upper end
  before it answers for u64). `_expr_read_bindings` counts the array a load
  names (`ArrayLoadIR`/`ArrayFieldIR`) and a field's binding, unlike the
  narrower `_expr_bindings`, so `i < a[0]` with `a[0] = i` in the body is still
  not used. The fact is merged both in the settle fixed point and in the head
  range update. Result: `sort-search` `while j > 0` keeps `j ∈ (1,7)` and
  `min-heap`'s inner `i`/`parent` ranges follow, removing **15 of the 17**
  remaining runtime bounds guards (`min-heap` 11, `sort-search` 4; the two
  left need element-level content reasoning).
- **In-place `.bss` count add** (`_Assembler.alu_store_rip_bss`): the
  `out_bytes` append path adds the copied length straight into the `.bss`
  count (`ADD qword [RIP+disp32], RCX`, 7 B) before `REP MOVSB`, instead of
  `ADD R8, RCX; REP MOVSB; MOV [RIP+disp32], R8` — −3 B and −1 instruction per
  program (REP MOVSB leaves RCX at zero, so the length is added first; the
  ADD's flags are not read before the helper returns).
- **Loop counter INC/DEC in memory** (`_emit_repeat`, `_emit_while`,
  `_emit_while` rotated): a loop counter that lives in a frame slot advances
  with `INC/DEC qword [rbp+disp]` (4 B) instead of `ADD qword [rbp+disp], ±1`
  (5 B). The following `JNE` re-tests its own flags, so INC/DEC's ZF is the
  same and its CF is not read. 6 sites: `monte-carlo-pi` 2, `xoshiro256` 4.
- **`delta == 1` conditional increment**: the branchless
  `<if test="CMP"><set name="x" value="x + 1"/></if>` adds the 0/1 spare
  register directly (`ADD dst, spare`, 3 B) instead of `LEA dst, [dst+spare*1]`
  (4–5 B). `xoshiro256` 1 site.

### 70.1 Size (compute kernels, algorithm corpus and whole Linux corpus)

14 algorithm programs (`.text`) before -> after.

| program | instructions | bytes | `.data` |
| --- | ---: | ---: | ---: |
| bitset-sieve | 154 -> **153** (-1) | 479 -> **476** (-3) | 8 -> 8 |
| crc32 | 118 -> **117** (-1) | 370 -> **367** (-3) | 80 -> 80 |
| fibonacci | 128 -> **127** (-1) | 400 -> **397** (-3) | 54 -> 54 |
| graph-bfs | 155 -> **154** (-1) | 494 -> **491** (-3) | 155 -> 155 |
| hash-table | 175 -> **174** (-1) | 572 -> **569** (-3) | 176 -> 176 |
| memory-pool | 209 -> **208** (-1) | 709 -> **706** (-3) | 256 -> 256 |
| min-heap | 206 -> **165** (-41) | 727 -> **558** (-169) | 91 -> **72** (-19) |
| monte-carlo-pi | 271 -> **270** (-1) | 910 -> **905** (-5) | 148 -> 148 |
| ring-buffer | 144 -> **143** (-1) | 458 -> **455** (-3) | 120 -> 120 |
| rle-roundtrip | 181 -> **180** (-1) | 585 -> **582** (-3) | 91 -> 91 |
| rule30 | 274 -> **273** (-1) | 892 -> **889** (-3) | 140 -> 140 |
| sort-search | 171 -> **148** (-23) | 563 -> **479** (-84) | 123 -> **104** (-19) |
| tiny-cpu | 246 -> **245** (-1) | 828 -> **825** (-3) | 80 -> 80 |
| xoshiro256 | 432 -> **429** (-3) | 1,548 -> **1,539** (-9) | 410 -> 410 |
| **TOTAL (14 programs)** | **2,864 -> 2,786 (-78, -2.72%)** | **9,535 -> 9,238 (-297, -3.11%)** | **1,932 -> 1,894 (-38)** |

Runtime bounds guards (`fault_array_bounds` helper references) **17 -> 2**
(remaining: `graph-bfs` 1, `rle-roundtrip` 1); the helper and its 19 B
`HTMLK_ARRAY_BOUNDS\n` message disappear from `min-heap` and `sort-search`.
All 14 algorithm programs keep identical stdout/stderr and exit status before
vs after. No timing measurement is claimed (code-size slice).

Whole Linux corpus (`examples/**`, 63 Linux-compiled programs): `.text` total
**35,828 -> 35,378 B (-450 B, -1.26%)**, 63/63 programs smaller, 0 larger;
`.data` **4,431 -> 4,393 B (-38 B)**. Largest reductions:
`examples/algorithms/min-heap.html` 727 -> 558 (-169),
`examples/algorithms/sort-search.html` 563 -> 479 (-84),
`examples/algorithms/xoshiro256.html` 1,548 -> 1,539 (-9),
`examples/algorithms/monte-carlo-pi.html` 910 -> 905 (-5),
`examples/primes-input.html` 1,167 -> 1,162 (-5),
`examples/read-line-words-upper.html` 878 -> 873 (-5),
`examples/sort-input.html` 1,775 -> 1,770 (-5); the other 56 programs shrink
by 3 B each.

14 compute kernels (`benchmark_compute.function_bytes`): all 14 extractable,
total **381 insns / 1,183 B unchanged** (`mix` 87, `branch` 51, `array` 89,
`calls` 61, `compound` 80, `phases` 199, `dead-stores` 34, `loop-constants` 55,
`invariant-prefix` 57, `local-cse` 45, `constant-branch` 31, `dyn-array` 173,
`noninline` 61, `stream` 160).

Ring3 HKEX and kernel objects: **0 changed** — all 162 `user`/`kernel` example
hashes are identical to baseline.

### 70.2 Correctness evidence

- New `LoopHeadTestBoundsAndTrimN267Tests` in `tests/test_native_perf_n2.py`
  (6 tests): `alu_store_rip_bss` and `mem_inc_dec` encodings, the guard-free
  `min-heap`/`sort-search` helpers vs the two guarded programs, the `out_bytes`
  helper's in-place RIP-relative add (and no `MOV [RIP], R8`), loop-counter
  INC/DEC in `monte-carlo-pi`/`xoshiro256`, and `delta == 1` using one LEA
  fewer with an execution check (`mix(20261212)` -> `20261213`).
- `python3 -m unittest discover -s tests -p 'test_native*.py'` — **878 tests
  OK, 1 skipped** (the QEMU Ring3 opt-in).
- `python3 scripts/test_native_linux.py` — **ALL NATIVE PROOFS PASS**.
- `python3 scripts/test_native_fuzz.py --cases 200 --seed 20261214` — **PASS**
  (200 compared cases, 40 agreed runtime faults).
- `python3 scripts/check_docs.py` — OK (23 documents).

### 70.3 Not claimed

This is a code-size slice: there is no timing claim. The guard removal relies
on the existing loop-invariant range analysis and only applies on the Linux
`_optimize_operands` path; the two remaining guards (`graph-bfs` queue tail,
`rle-roundtrip` decoded index) need element-level content reasoning and are
left for a later slice. Ring3 and kernel images are byte-identical. The QEMU
Ring3 opt-in test was skipped in the local sandbox. The pre-existing store
RCX-clobber miscompilation (#482) was still open at this snapshot (fixed later
by PR #488, N2.66, `b8c3c49`).

## 71. N2.68 — ENTER frame prologues, 32-bit helper encodings, an out_bytes tail jump and merged literal prints (2026-12-31)

**Partly reverted (PR #502):** the `ENTER` frame prologue described here was
replaced again by `PUSH RBP; MOV RBP, RSP; ADD RSP, -N` after a timing check
(§73 below). The other three N2.68 changes remain.

Linux-only change behind the existing `_optimize_operands` gate, so Ring3 and
kernel emission is byte-identical. Four codegen size trims:

- **`ENTER imm16, 0` frame prologue** (`_Assembler.enter_frame`): when
  `0 < frame.size <= 0xFFFF`, the `PUSH RBP; MOV RBP, RSP; ADD RSP, -N`
  prologue (8 B with an imm8 reservation, 11 B with imm32) becomes one
  `ENTER imm16, 0` (`C8 iw 00`, 4 B). Applied to the entry prologue, the
  framed function prologue and the framed helper prologues (print_u64,
  print_u64_raw, print_i64/eprint_i64 negative path, eprint_u64,
  eprint_u64_raw, the input helpers, fault_array_bounds). `ENTER` with
  nesting level 0 performs exactly the same push/mov/sub, changes no flags,
  and still pairs with the existing `LEAVE; RET` epilogue. A zero-size frame
  (no prologue at all) and a frame above 0xFFFF keep the old form.
- **32-bit helper encodings**: `_Assembler.cmp_r32_imm` (`83 /7 ib` for a
  small immediate, `81 /7 id` otherwise), `_Assembler.mov_store_rip_bss_imm8`
  (`C6 05 disp32 ib`, 7 B) and `_Assembler.mov_store_rip_bss32`
  (`89 05 disp32`, 6 B). The `write_fd` failure path compares the fd 32-bit
  (every caller passes it zero-extended) and sets the stdout error word with a
  one-byte store (the word starts zero and is read as a qword); `flush_stdout`
  clears the `.bss` count with a 32-bit store (the count never exceeds 65536).
- **`out_bytes` tail jump**: the direct path of `out_bytes` (a write of at
  least a buffer's worth) ends with `JMP write_fd` instead of
  `CALL write_fd; RET` — `out_bytes` has no frame and returns nothing, so
  `write_fd`'s `RET` returns straight to `out_bytes`' caller.
- **Adjacent literal stdout `<print>` merge** (`_emit_print_text_run`): two or
  more consecutive stdout `PrintTextIR` statements in the same statement list
  (no side effect, fault or branch target between them) append their payloads
  to one `_data_blob` and reach it with one `out_bytes` call instead of one
  setup per statement. The byte stream and `.data` total are unchanged; a
  value print, an stderr print or a control-flow statement between them keeps
  them separate.

### 71.1 Size (compute kernels, algorithm corpus and whole Linux corpus)

14 algorithm programs (`.text`) before -> after.

| program | instructions | bytes | `.data` |
| --- | ---: | ---: | ---: |
| bitset-sieve | 153 -> **147** (-6) | 476 -> **464** (-12) | 8 -> 8 |
| crc32 | 117 -> **109** (-8) | 367 -> **351** (-16) | 80 -> 80 |
| fibonacci | 127 -> **121** (-6) | 397 -> **382** (-15) | 54 -> 54 |
| graph-bfs | 154 -> **148** (-6) | 491 -> **476** (-15) | 155 -> 155 |
| hash-table | 174 -> **168** (-6) | 569 -> **554** (-15) | 176 -> 176 |
| memory-pool | 208 -> **202** (-6) | 706 -> **691** (-15) | 256 -> 256 |
| min-heap | 165 -> **159** (-6) | 558 -> **543** (-15) | 72 -> 72 |
| monte-carlo-pi | 270 -> **254** (-16) | 905 -> **862** (-43) | 148 -> 148 |
| ring-buffer | 143 -> **137** (-6) | 455 -> **443** (-12) | 120 -> 120 |
| rle-roundtrip | 180 -> **174** (-6) | 582 -> **567** (-15) | 91 -> 91 |
| rule30 | 273 -> **263** (-10) | 889 -> **863** (-26) | 140 -> 140 |
| sort-search | 148 -> **142** (-6) | 479 -> **467** (-12) | 104 -> 104 |
| tiny-cpu | 245 -> **239** (-6) | 825 -> **810** (-15) | 80 -> 80 |
| xoshiro256 | 429 -> **407** (-22) | 1,539 -> **1,479** (-60) | 410 -> 410 |
| **TOTAL (14 programs)** | **2,786 -> 2,670 (-116, -4.16%)** | **9,238 -> 8,952 (-286, -3.10%)** | **1,894 -> 1,894 (0)** |

Runtime bounds guards stay at **2** (`graph-bfs` 1, `rle-roundtrip` 1). All 14
algorithm programs keep identical stdout/stderr and exit status before vs
after. No timing measurement is claimed (code-size slice); `ENTER` is
microcoded on some x86-64 implementations, so a later timing check could
narrow the prologue to frames of 128 bytes or more.

Whole Linux corpus (`examples/**`, 64 Linux-compiled programs): `.text` total
**35,758 -> 34,704 B (-1,054 B, -2.95%)**, 64/64 programs smaller, 0 larger;
`.data` **4,432 -> 4,432 B (0)**. Largest reductions:
`examples/algorithms/xoshiro256.html` 1,539 -> 1,479 (-60),
`examples/algorithms/monte-carlo-pi.html` 905 -> 862 (-43),
`examples/quicksort-input.html` 1,831 -> 1,799 (-32),
`examples/nested-structs-kernel.html` 716 -> 685 (-31),
`examples/framebuffer-kernel.html` 301 -> 273 (-28),
`examples/user-programs/html-struct-values-report.html` 637 -> 610 (-27),
`examples/bytes-ref-param.html` 858 -> 831 (-27),
`examples/algorithms/rule30.html` 889 -> 863 (-26),
`examples/sort-input.html` 1,770 -> 1,746 (-24),
`examples/user-programs/html-struct-report.html` 502 -> 479 (-23); the rest
shrink by 15-22 B each.

14 compute kernels (`benchmark_compute.function_bytes`): all 14 extractable,
total **381 insns / 1,183 B -> 371 insns / 1,157 B (-10 / -26)**
(`mix` 87, `branch` 51, `array` 89 -> 85, `calls` 61, `compound` 80,
`phases` 199, `dead-stores` 34, `loop-constants` 55 -> 51,
`invariant-prefix` 57 -> 53, `local-cse` 45, `constant-branch` 31,
`dyn-array` 173 -> 166, `noninline` 61, `stream` 160 -> 153).

Ring3 HKEX and kernel objects: **0 changed** — all 164 `user`/`kernel` example
hashes are identical to baseline.

### 71.2 Correctness evidence

- New `PrologueAndHelperTrimN268Tests` in `tests/test_native_perf_n2.py`
  (5 tests): the helper `ENTER 32, 0` prologue, `enter_frame` encoding and its
  imm16 limit, the `out_bytes` tail jump landing on `write_fd` with no `RET`,
  two adjacent literal prints using one `out_bytes` call (three with a value
  print between them, and `ab\ncd\n` on stdout), and the 32-bit helper
  encodings (`83 ff 01`, `C6 05`, `89 05`).
- Four existing assertions updated for the new encodings: the framed function
  prologue bytes (`test_native_backend.py`, `test_native_frameless_return.py`),
  the `dyn-array` kernel length 173 -> 166
  (`test_native_nested_let_homes.py`), and the `write_fd` fd compare and
  error-word store (`test_native_perf_n2.py`).
- `python3 -m unittest discover -s tests -p 'test_native*.py'` — **883 tests
  OK, 1 skipped** (the QEMU Ring3 opt-in).
- `python3 scripts/test_native_linux.py` — **ALL NATIVE PROOFS PASS**.
- `python3 scripts/test_native_fuzz.py --cases 200 --seed 20261214` — **PASS**
  (200 compared cases, 40 agreed runtime faults).
- `python3 scripts/check_docs.py` — OK (23 documents).

### 71.3 Not claimed

This is a code-size slice: there is no timing claim, and `ENTER`'s cost is
microarchitecture-dependent. The 32-bit helper forms are applied by hand only
where the upper half is known zero or a qword read of a zero-initialised word
is unchanged; there is no automatic analysis. The print merge only joins
adjacent statements in one flat list (a print inside an `if` arm is not
merged). Ring3 and kernel images are byte-identical. The QEMU Ring3 opt-in
test was skipped in the local sandbox.

## 72. N2.69 — a zero-based `<for>` index shares the counter slot, print helpers swap with XCHG and tail-jump (2026-12-31)

**Current baseline after PR #502:** §73 below reverts the N2.68 `ENTER` frame
prologue, so the post-revert tree is 2,738 instructions / 9,064 B on the 14
algorithm programs, 35,186 B `.text` on the 64-program Linux corpus and 381
instructions / 1,183 B on the 14 compute kernels. That post-revert tree (not
the 8,888 B figure in §72.1) is the starting baseline for the next
optimization slice (N2.70). The N2.69 changes themselves are unaffected.

Linux-only change behind the existing `_optimize_operands` gate, so Ring3 and
kernel emission is byte-identical. Three codegen size trims:

- **Zero-based `<for>` index alias** (`_make_frame`, `_Frame.repeat_index_aliases`,
  `_emit_repeat`): when the compact layout has a `<for>` whose index starts at
  0 (`first in (None, 0)`), is not register-homed, is not a loop-counter home,
  and the body never stores to the index binding (`_repeat_index_written`), the
  index gets no slot of its own. `slots[index.id]` names the loop's hidden
  counter temp slot instead, and the loop head's per-iteration copy
  (`MOV RAX,[counter]; ADD RAX,first; MOV [index],RAX`) disappears. With
  `first == 0` the binding's value is the visible counter word, and a body that
  never writes it cannot diverge from it; a nonzero `first` or any store to the
  index in the body keeps the old slot and copy.
- **Print helper entry `XCHG`**: `_emit_print_u64_raw`, `_emit_print_u64`,
  `_emit_eprint_u64_raw` and `_emit_eprint_u64` begin with `XCHG RAX, RDI`
  (2 B, `REX.W 90+rd`) instead of `MOV RAX, RDI` (3 B). RDI is read once at
  entry and dead afterwards; `XCHG` changes no flag.
- **Helper tail jumps**: `print_i64(_raw)` ends with `LEAVE; JMP print_u64(_raw)`,
  `eprint_i64(_raw)` with `LEAVE; JMP eprint_u64(_raw)`, and
  `eprint_u64(_raw)` with `LEAVE; JMP write_fd` (after `MOV RDX, 2`), replacing
  `CALL H; LEAVE; RET`. The target helpers end in `RET` with no frame of their
  own, so the jump returns straight to the original caller. When the target is
  the very next helper the assembler drops the fall-through jump.

### 72.1 Size

14 algorithm programs (`.text`) before -> after.

| program | instructions | bytes | `.data` |
| --- | ---: | ---: | ---: |
| bitset-sieve | 147 -> **147** (0) | 464 -> **463** (-1) | 8 -> 8 |
| crc32 | 109 -> **109** (0) | 351 -> **350** (-1) | 80 -> 80 |
| fibonacci | 121 -> **121** (0) | 382 -> **381** (-1) | 54 -> 54 |
| graph-bfs | 148 -> **148** (0) | 476 -> **475** (-1) | 155 -> 155 |
| hash-table | 168 -> **168** (0) | 554 -> **553** (-1) | 176 -> 176 |
| memory-pool | 202 -> **202** (0) | 691 -> **690** (-1) | 256 -> 256 |
| min-heap | 159 -> **159** (0) | 543 -> **542** (-1) | 72 -> 72 |
| monte-carlo-pi | 254 -> **252** (-2) | 862 -> **850** (-12) | 148 -> 148 |
| ring-buffer | 137 -> **137** (0) | 443 -> **442** (-1) | 120 -> 120 |
| rle-roundtrip | 174 -> **174** (0) | 567 -> **566** (-1) | 91 -> 91 |
| rule30 | 263 -> **263** (0) | 863 -> **862** (-1) | 140 -> 140 |
| sort-search | 142 -> **142** (0) | 467 -> **466** (-1) | 104 -> 104 |
| tiny-cpu | 239 -> **239** (0) | 810 -> **809** (-1) | 80 -> 80 |
| xoshiro256 | 407 -> **401** (-6) | 1,479 -> **1,439** (-40) | 410 -> 410 |
| **TOTAL (14 programs)** | **2,670 -> 2,662 (-8, -0.30%)** | **8,952 -> 8,888 (-64, -0.71%)** | **1,894 -> 1,894 (0)** |

Runtime bounds guards stay at **2** (`graph-bfs` 1, `rle-roundtrip` 1). All 14
algorithm programs keep identical stdout/stderr and exit status before vs
after. No timing measurement is claimed (code-size slice). The per-program
-1 B is the `print_u64` entry `XCHG`; the index alias accounts for
`monte-carlo-pi` -2 / -11 and `xoshiro256` -6 / -39; the remaining bytes are
the helper tail jumps.

Whole Linux corpus (`examples/**`, 64 Linux-compiled programs): `.text` total
**34,704 -> 34,552 B (-152 B, -0.44%)**, 61/64 programs smaller, 0 larger;
`.data` **4,432 -> 4,432 B (0)**. Largest reductions:
`examples/algorithms/xoshiro256.html` 1,479 -> 1,439 (-40),
`examples/algorithms/monte-carlo-pi.html` 862 -> 850 (-12),
`examples/user-programs/html-nested-struct-report.html` (-7),
`examples/nested-structs-kernel.html` (-7), then several programs by -5.

14 compute kernels (`benchmark_compute.function_bytes`): unchanged at
**371 insns / 1,157 B** — these workloads emit none of the i64/eprint helpers
and their `print_u64` sites are reached through the same entry, so the alias
and tail-jump changes do not appear there.

Ring3 HKEX and kernel objects: **0 changed** — all 164 `user`/`kernel` example
hashes are identical to baseline.

### 72.2 Correctness evidence

- New `RepeatIndexAliasAndHelperTrimN269Tests` in `tests/test_native_perf_n2.py`
  (4 tests): a zero-based `<for>` index in a crowded frame aliases the counter
  temp slot (and runs to `150\n`), a `first="1"` loop or one that stores to its
  index keeps its own slot, the print helpers carry `48 97` (`XCHG RAX, RDI`)
  and no `48 89 f8`, and the six i64/eprint helpers end in `LEAVE` + a jump to
  their u64/`write_fd` target (or fall through into it) with no `RET`, running
  `-5\n-5` on stdout and stderr.
- No existing assertion needed changing.
- `python3 -m unittest discover -s tests -p 'test_native*.py'` — **887 tests
  OK, 1 skipped** (the QEMU Ring3 opt-in).
- `python3 scripts/test_native_linux.py` — **ALL NATIVE PROOFS PASS**.
- `python3 scripts/test_native_fuzz.py --cases 200 --seed 20261214` — **PASS**
  (200 compared cases, 40 agreed runtime faults).
- `python3 scripts/check_docs.py` — OK (23 documents).

### 72.3 Not claimed

This is a code-size slice: there is no timing claim. The index alias applies
only to the compact Linux layout, a zero-based `<for>` whose index is not
register-homed and never written in its body; `<repeat times>` loops have no
index and are untouched. The tail jumps are emitted only under the Linux gate;
Ring3 and kernel images are byte-identical. The QEMU Ring3 opt-in test was
skipped in the local sandbox.

## 73. Revert — the ENTER frame prologue is three instructions again (2026-12-31)

N2.68 replaced the frame prologue (`PUSH RBP; MOV RBP, RSP; ADD RSP, -imm`)
with `ENTER imm16, 0` (4 B) and claimed no timing result. A direct
execution-time check on 2026-12-31 (prompted by June Agent's PR #500
comment) measured the ENTER prologue costing CPU on output-heavy Linux
programs, so `_Assembler.enter_frame` emits the three instructions again.
This is a revert, not a new optimization slice; it is Linux-only and inside
the existing `_optimize_operands` gate, so Ring3 and kernel emission is
byte-identical.

### 73.1 Timing measurement (same VM, one host)

Method: the three `benchmarks/linux` programs built with
`compiler.native_x86.compile_source` at `910501e` (N2.66), `af5623e`
(N2.67), `38f865f` (N2.68), the point recorded as `917613f` (N2.69; see the
SHA note below) and `38f865f` with `enter_frame` reverted; 5 warmups + 101
ABBA-interleaved trials each, child CPU time (`getrusage(RUSAGE_CHILDREN)`),
stdout hash identical to the oracle, self-vs-self control ratio 1.00.

| pair | fizzbuzz | wordcount (22 MiB stdin) | bytes-upper-loop |
|---|---:|---:|---:|
| 910501e -> af5623e (N2.67) | 0.99 | 0.99 | 0.99 |
| af5623e -> 38f865f (N2.68, ENTER) | **1.17-1.19** | **1.06-1.08** | 1.00-1.03 |
| 38f865f -> 917613f (recorded as N2.69) | 1.00 | 1.01 | 0.96 |
| 38f865f -> ENTER reverted (all sites) | **0.89** | **0.90** | 1.06 |

- A 20M-iteration compute-heavy loop was 1.00 across N2.67 -> N2.68 and
  after the revert: the ENTER cost shows on programs that call helpers
  often (`print_u64`, `stdin_getc`), not on tight loops.
- Reverting only the helper-site ENTER recovers it; reverting only the
  codegen frame sites does not (1.00 / 0.99).
- SHA note: `917613f` is the N2.68 docs-sync merge (its compiler tree equals
  `38f865f`'s) and predates the N2.69 code commit `c203e6e`, so the
  1.00 / 1.01 / 0.96 row recorded against it is a same-code control, not an
  N2.68 -> N2.69 comparison; the revert signal is unaffected. The PR #502
  body reports base `c203e6e` (N2.69) -> this PR: fizzbuzz child CPU -16.6%
  (wall -22.9%), wordcount 22 MiB stdin CPU -12.0% (wall -31.0%),
  bytes-upper-loop +4.2%, compute-heavy loop +0.11% (unchanged).
- This is a single-VM signal, not a certified benchmark; the repo harness
  (`scripts/benchmark_linux.py`) was not used for the cross-commit
  comparison. No claim beyond these workloads.

### 73.2 Size cost of the revert

- 14 algorithm programs `.text`: 2,662 insns / 8,888 B -> **2,738 / 9,064
  (+76 insns, +176 B)**; `.data` 1,894 unchanged.
- Fixed kernels (14): 371 insns / 1,157 B -> **381 / 1,183 (+10, +26)**
  (`dyn-array` 166 -> 173, `invariant-prefix` 53 -> 57, `loop-constants`
  51 -> 55, `stream` 153 -> 160).
- Linux corpus (64 programs): 34,552 -> **35,186 B (+634)**, 62 programs
  larger (2 unchanged), `.data` 4,432 unchanged.
- Linux workloads: fizzbuzz 416 -> 424 B, wordcount 644 -> 651 B,
  bytes-upper-loop 406 -> 410 B.
- Ring3 HKEX and kernel objects: **0 changed** — all 164 `user`/`kernel`
  example hashes identical to baseline.

### 73.3 Correctness evidence

- Updated assertions: `PrologueAndHelperTrimN268Tests` in
  `tests/test_native_perf_n2.py` now checks the three-instruction helper
  prologue (`55 48 89 e5 48 83 c4 e0`) and `enter_frame` encodings;
  `test_native_frameless_return.py` and `test_native_backend.py` expect the
  three-instruction framed prologue; `test_native_nested_let_homes.py`
  expects `dyn-array` 173 B again.
- `python3 -m unittest discover -s tests -p 'test_native*.py'` — see the
  PR body.
- `python3 scripts/test_native_linux.py`, `scripts/test_native_fuzz.py
  --cases 200 --seed 20261214`, `scripts/check_docs.py` — see the PR body.

### 73.4 Not claimed

This is a revert of a size-only change after a timing signal; it does not
claim a speedup beyond the measured ratios above, and the measurement is
one VM. The other N2.68 changes (32-bit helper encodings, the `out_bytes`
tail jump, merged literal prints) are untouched. Ring3 and kernel images
are byte-identical.

### 73.5 Current baseline after the revert (start point for N2.70)

After #502 (`a041e14`): 14 algorithm programs 2,738 instructions / 9,064 B
`.text` and `.data` 1,894 B; 64-program Linux corpus 35,186 B `.text` /
4,432 B `.data`; 14 compute kernels 381 instructions / 1,183 B; runtime bounds
guards 2; Ring3 and kernel 164 `user`/`kernel` example hashes unchanged. The
N2.70 slice (§74) measured against this tree, not against the 8,888 B N2.69
figure in §72.1.

## 74. N2.70 — hot-path codegen trims and the #500 for-index alias fix (2026-12-31)

Linux-only change behind the existing `_optimize_operands` gate, so Ring3 and
kernel emission is byte-identical (164/164 `user`/`kernel` example hashes).
Unlike the code-size-only slices N2.61–N2.69, N2.70 **deliberately spends bytes
for measured speed** and records the cost below (§74.4).

### 74.1 The #500 for-index alias write fix (P1 regression from N2.69, audit Bug 1)

N2.69's zero-based `<for>` index alias decided "the body never stores to the
index" from `SetIR` alone. `<read count="i">`, `<read eof="i">`,
`<input ok="i">` and bytes `<let count="i">` also overwrite a binding, so a
loop whose body wrote its index that way shared the counter slot and ran 1
iteration where the C oracle ran 3. Both alias decisions
(`_loop_index_alias_homes.writes`, `_repeat_index_written`) now call one
`_binding_written()` predicate that mirrors `_written_bindings()` (a test pins
the two equal on every binding effect), and a write through any of those IR
nodes declines the alias. The simpler register-alias path is covered too.

### 74.2 N2.70 codegen trims

- **Magic-modulo zero tests**: for a magic-reciprocal `d`, `(x % d) == 0` /
  `!= 0` is true iff `q * d == x`, so one `CMP RAX, RDX` replaces `SUB` +
  `TEST` (`fizzbuzz`: 3 tests per line). Falls back to the ordinary compare
  when `d` has no add-free magic (`7`; powers of two stay `TEST`).
- **Reloaded dividends**: a magic remainder with a leaf dividend in a register
  home or slot re-reads it after the multiply-high instead of parking it in
  scratch (one fewer instruction, 2–3 B smaller per `%`).
- **Direct indexed `bytes` RMW**: `text[i] = text[i] - imm` names the indexed
  frame byte directly (`alu8_mem_imm_indexed`) instead of a `LEA RCX` first
  (`bytes-upper-loop`'s second loop drops one instruction per byte).
- **stdin / `<input>` helpers**: `stdin_getc` compares the read position with
  the `.bss` end word in place (`cmp_r64_rip_bss`); `read_word` / `read_line`
  compare capacity in memory, store through `[buf + n]`
  (`mov_byte_store_base_indexed`), fold the whitespace/digit subtract into one
  `LEA`, and compare the getc EOF sentinel in the low 32-bit word;
  `input_parse` uses the same `LEA` folds.
- **Loop-only two-digit decimal printer**: for a program that prints a value
  **inside a loop** (`_has_loop_value_print`), `print_u64`,
  `print_u64_raw`, `eprint_u64` and `eprint_u64_raw` divide by 100 (gcc's
  exact form: `y = x >> 2; umulhi(y, 0x28F5C28F5C28F5C3) >> 2`), index a
  100-entry two-digit ASCII table in `.data` with `r = x - 100*q`, store the
  pair with one 16-bit `MOV` (`mov_store16_base`) and trim one padded leading
  `'0'`. A program that prints values only outside loops keeps the smaller
  one-digit helper and emits no table.

### 74.3 Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: the fixed `benchmarks/linux` workloads built with the same build,
5 warmups + 101 ABBA-interleaved trials, child CPU time
(`getrusage(RUSAGE_CHILDREN)`), stdout sha256 identical to the oracle,
self-vs-self control 0.999–1.006 (±0.5 % noise). Ratios are
`candidate / base` pooled-median (`n=101`).

| workload | base median (IQR) ms | N2.70 median (IQR) ms | ratio | paired median |
| --- | ---: | ---: | ---: | ---: |
| `fizzbuzz` (1,000,000 lines) | 6.628 (6.567–6.722) | **5.690** (5.625–5.792) | **0.8585** | 0.8568 |
| `bytes-upper-loop` (64 KiB × 64 rounds) | 3.731 (3.666–3.836) | **3.670** (3.584–3.802) | **0.9837** | 0.9875 |
| `wordcount` (22 MiB stdin) | 43.201 (42.098–44.044) | **42.073** (39.050–44.017) | **0.9739** | 0.9552 |
| `compute` control (20M-iteration xorshift loop) | 19.781 (19.502–20.034) | 19.814 (19.538–20.057) | 1.0017 | 1.0012 |

- Output-heavy numeric printing (`fizzbuzz`) is ~14 % faster with
  non-overlapping IQRs; an independent earlier session with the same build
  gave 0.8515 / 0.8533. `bytes-upper-loop` ~1.3–1.6 % faster; `wordcount`
  ~2.6–4.5 % faster (wider IQR, 101 paired trials); the compute-only control
  is unchanged.
- No GCC ratio is claimed: local `g++ -O2 -static` reference binaries are not
  usable here (`benchmarks/linux/*.cpp` use iostream/endl; fizzbuzz 65.8 ms).

### 74.4 Size — the honest cost of the speed

`.text` bytes; `.data` noted separately.

Benchmark workloads: `fizzbuzz` 423 → 436 B (+13; `.data` 43 → 251, the
loop-only pair table), `bytes-upper-loop` 409 → 404 B (−5), `wordcount`
658 → 640 B (−18).

14 algorithm programs (`examples/algorithms/`): `.text` **9,064 → 9,400 B
(+336, +3.7 %)**, `.data` **1,894 → 4,294 B (+2,400)**. 12 of 14 gain the
loop-only two-digit printer (**+28 B `.text`, +200 B net `.data`**: the
200-byte table, the `/10` reciprocal word swapped for the `/100` word);
`crc32` (362 B) and `monte-carlo-pi` (870 B) are unchanged.

| program | `.text` | `.data` |
| --- | ---: | ---: |
| bitset-sieve | 471 → 499 (+28) | 8 → 208 |
| crc32 | 362 → 362 (0) | 80 → 80 |
| fibonacci | 389 → 417 (+28) | 54 → 254 |
| graph-bfs | 486 → 514 (+28) | 155 → 355 |
| hash-table | 564 → 592 (+28) | 176 → 376 |
| memory-pool | 701 → 729 (+28) | 256 → 456 |
| min-heap | 553 → 581 (+28) | 72 → 272 |
| monte-carlo-pi | 870 → 870 (0) | 148 → 148 |
| ring-buffer | 450 → 478 (+28) | 120 → 320 |
| rle-roundtrip | 577 → 605 (+28) | 91 → 291 |
| rule30 | 881 → 909 (+28) | 140 → 340 |
| sort-search | 474 → 502 (+28) | 104 → 304 |
| tiny-cpu | 820 → 848 (+28) | 80 → 280 |
| xoshiro256 | 1,466 → 1,494 (+28) | 410 → 610 |
| **TOTAL (14 programs)** | **9,064 → 9,400 (+336, +3.7 %)** | **1,894 → 4,294 (+2,400)** |

Whole Linux corpus (`examples/**`, 64 programs): `.text` **35,186 → 35,765 B
(+579)**, `.data` **4,432 → 9,432 B (+5,000)**. 25 loop-printing programs net
+11..+31 B (the +28 B printer minus the input/mod trims where both apply,
`primes-list` +13, `quicksort-input` +11, `sort-input` +11), 6 programs
without a loop value print shrink (`input-ok-flag` −32, `primes-input` −15,
`read-line-words-upper` −11, `read-lines-count` −11, `bytes-buffer` −3,
`division-kernel` −3), 33 unchanged.

14 fixed compute kernels (`benchmark_compute.function_bytes`): **unchanged
1,183 B** (`mix` 87, `branch` 51, `array` 89, `calls` 61, `compound` 80,
`phases` 199, `dead-stores` 34, `loop-constants` 55, `invariant-prefix` 57,
`local-cse` 45, `constant-branch` 31, `dyn-array` 173, `noninline` 61,
`stream` 160).

This slice deliberately spends bytes for measured speed: the loop-only
two-digit printer is +28 B `.text` / +200 B net `.data` per loop-printing
program, which is why the algorithm `.text` total grows. Programs that print
only outside loops are untouched by that change. Ring3 and kernel keep the
one-digit helper and emit no table.

### 74.5 Correctness evidence (local sandbox, final HEAD)

- New `HotPathTrimN270Tests` (11 tests) and 4 for-index alias regression tests
  in `tests/test_native_perf_n2.py`: fused `CMP` and `!=` branch flip, fallback
  for non-magic `7`, boundary execution vs Python (`0..2^64-1` around
  multiples of 15/26), reloaded home dividend bytes, direct indexed byte RMW,
  stdin helper encodings + whitespace/refill execution, `<input>` `LEA` folds,
  two-digit printer range (`0..220`, `9999999999999999999`,
  `-1000000007` on stderr), loop-only gating (plain vs looped `.data`),
  Ring3/kernel keep the one-digit helper and no table, and mocks refusing
  every new Linux-only method on Ring3/kernel. Updated
  `ByteRmwAndDirectCompareTests.test_proven_bytes_rmw_emits_sub_byte` to the
  indexed encoding.
- `python3 -m unittest discover -s tests -p 'test_native*.py'` — **902 tests
  OK** (7 skipped: QEMU Ring3 opt-ins and optional-tool skips).
- `python3 scripts/test_native_linux.py` — **ALL NATIVE PROOFS PASS**
  (48 PASS lines).
- `python3 scripts/test_native_fuzz.py` — **PASS** on fresh seeds
  `--cases 500 --seed 20261233`, `--cases 300 --seed 20261234`,
  `--cases 200 --seed 20261214`.
- Ring3 + kernel images over `examples/**`: **164/164 hashes identical** to
  base `a041e14` (user and kernel).
- `check_docs.py` OK (23 documents), `roadmap.py --check` valid,
  `agent_feature_map.py validate` 48 features.

### 74.6 Not claimed

- No GCC ratio (see §74.3); no cross-host or kernel/Ring3 timing.
- `wordcount`'s gain is within a noisier IQR; the paired median (0.955) and
  two independent sessions agree in direction (0.94–0.97).
- The two-digit table costs +200 B `.data` per loop-printing program by
  design; programs that do not print values in a loop pay nothing.
- The `#500` alias fix closes the write-effect gap for
  `SetIR`/`ReadIR`/`InputIR`/`ArrayDeclIR` only; no other alias rule was
  widened.
- The QEMU Ring3 opt-in tests and C-backend `-fsanitize=undefined` subtests
  that need a local libubsan were not run in the local sandbox (CI covers
  them).

## 75. N2.71 — register-resident table word scanner for `<read mode="word">` (2026-12-31)

Linux-only change behind the existing `_optimize_operands` gate, so Ring3 and
kernel emission is byte-identical (164/164 `user`/`kernel` example hashes);
those targets never emit the scanner or the table. The next measured
wall-clock bottleneck on the fixed Linux workloads was the `<read mode="word">`
path: `wordcount` over 22 MiB of stdin called `stdin_getc` once per input byte
(`CALL` + `RET`, a RIP-relative load and store of the `.bss` cursor, and a
two-compare whitespace test every byte). N2.71 turns `read_word` into a
register-resident loop that classifies bytes through one 256-entry `.data`
table.

### 75.1 What changed (`compiler/native_x86.py`)

- **`_emit_read_word` (Linux gate): register-resident word scanner.**
  - Keeps the stdin cursor (`RSI`), its end (`RDX`), the buffer (`RDI`) and
    the capacity (`RCX`) for the whole call; the classification table address
    stays in `R11`.
  - Hot path per content byte — 10 instructions, no call, no `.bss` access:
    `CMP R8, RCX` / `JAE out_of_range` / `MOV [rdi+r8], al` / `INC R8` /
    `CMP RSI, RDX` / `JAE refill` / `MOVZX EAX, byte [rsi]` / `INC RSI` /
    `CMP byte [r11+rax], 0` / `JNE word_loop`.
    Before (per content byte): `CMP r8,[rbp-16]` + `JAE` + `MOV rdx,[rbp-8]` +
    `MOV [rdx+r8],r9b` + `INC r8` + `CALL stdin_getc` (`MOV rsi,[ptr]`,
    `CMP rsi,[end]`, `JB`, `MOVZX`, `INC`, `MOV [ptr],rsi`, `RET`) +
    `CMP eax,-1`/`JE` + `CMP r9,0x20`/`JE` + `LEA r10,[r9-9]`/`CMP`/`JBE` +
    `JMP` — 23 instructions including two pointer-memory round trips per byte.
  - The whitespace-skip loop is the same 6-instruction inline fetch with
    `CMP byte [r11+rax], 0` / `JE skip`; the first content byte falls through
    into the store loop.
  - `stdin_getc` still serves the 64 KiB refill (flushing buffered stdout
    first) and reports EOF. Because it clobbers `RAX/RCX/RDX/RSI/RDI/R11` and
    preserves `R8-R10`, the two cold refill stubs write the cursor back to
    `BSS_STDIN_PTR`, call `stdin_getc`, and reload cursor/end/buffer/cap/table.
    The `.bss` cursor is written only on entry to a refill and once on return —
    a following `<read mode="line">`/word read continues exactly where the
    scanner stopped.
- **`INPUT_WORD_TABLE` (256 B `.data`)** — entry `b` is 1 for a content byte,
  0 for ASCII whitespace (`0x20` or `0x09..0x0D`), the same predicate as
  `htmlk_input_space` / `<input>`. Emitted only when `read_word` is emitted.
- **`_Assembler.cmp_byte_base_index_imm8`** — `CMP byte [base + index], imm8`
  (`80 /7 ib`, scale-1 SIB, mod=00), used for the table lookup.

The `else` (gate-off) body of `read_word` is the previous byte-at-a-time
`stdin_getc` scanner with the same contract; no Ring3/kernel artifact can
reach it.

### 75.2 Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: 5 warmups + **101 ABBA-interleaved paired trials**, child CPU time
(`ru_utime + ru_stime`), stdout sha256 checked against the oracle before
timing (`wordcount` 22 MiB input → sha256 `ea05fa9a3f08…` identical for both
builds). Ratios are candidate / base pooled median (`n=101`); base is the
N2.70 compiler tree `24aa512`. A self-vs-self control on this VM is
0.995–1.003 (±0.5 % noise).

| workload | base median (IQR) ms | N2.71 median (IQR) ms | ratio | paired median |
| --- | ---: | ---: | ---: | ---: |
| `wordcount` (22 MiB stdin) | 35.346 (34.991–35.874) | **12.706** (12.463–13.021) | **0.3595** | 0.3589 |
| `fizzbuzz` (1,000,000 lines) | 5.301 (5.216–5.376) | 5.294 (5.203–5.404) | 0.9987 | 0.9992 |
| `bytes-upper-loop` (64 KiB × 64) | 3.515 (3.445–3.603) | 3.492 (3.433–3.584) | 0.9935 | 0.9944 |
| `compute` control (20M xorshift) | 18.671 (18.423–19.069) | 18.773 (18.464–19.034) | 1.0055 | 0.9999 |

- `wordcount` is **2.78× faster** (64 % less CPU time). An independent second
  session on another 22 MiB input reproduced it: 35.369 → 12.710 ms, ratio
  0.3594, paired 0.3595.
- The `fizzbuzz`, `bytes-upper-loop` and `compute` ELF binaries are
  **byte-identical** to the base build (`compile_source` of the same sources),
  so their rows are noise-floor controls only; this slice changes no code
  those programs contain.
- The absolute base numbers differ from §74.3's session (`wordcount` 42.073 ms
  there vs 35.346 ms here); compare ratios within one session only.
- Single-VM signal, not a certified benchmark; no GCC ratio is claimed.

### 75.3 Size (exact bytes; re-measured on `086636c` during the docs sync)

| workload | `.text` base → N2.71 | `.data` base → N2.71 |
| --- | ---: | ---: |
| `fizzbuzz` | 436 → 436 (identical binary) | 251 → 251 |
| `bytes-upper-loop` | 404 → 404 (identical binary) | 16 → 16 |
| `compute` control | 292 → 292 (identical binary) | 8 → 8 |
| `wordcount` | 640 → **742 (+102)** | 63 → **319 (+256)** |

- The whole `examples/**` Linux corpus (64 programs): `.text` **35,765 →
  35,765 (0)**, `.data` **9,432 → 9,432 (0)** — no example uses
  `mode="word"`, so the table is not emitted anywhere else. 14
  `examples/algorithms/` programs: `.text` 9,400 → 9,400 (0), `.data`
  4,294 → 4,294 (0).
- Inside `wordcount`, the `read_word` helper grows from 135 B to ~244 B
  (inline scan loop + two duplicated cold refill stubs) and adds the 256 B
  table (4 cache lines). This slice deliberately spends bytes for the measured
  2.78× speedup on the workload that uses them, and only programs that emit
  `read_word` pay it.
- 14 fixed compute kernels (`benchmark_compute.function_bytes`): **unchanged
  1,183 B** (no read path).
- Ring3 + kernel example images over `examples/**`: **164/164 sha256
  identical** to `24aa512` (user and kernel, `compile_user_source` /
  `compile_kernel_source`).

### 75.4 Correctness evidence (local sandbox, final PR HEAD `e09e176`)

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — **914 tests
  OK** (7 skipped: QEMU Ring3 opt-ins and optional-tool skips), with host gcc
  via the PR's local static musl wrapper and `objcopy`/`node` on PATH.
  - New `tests/test_native_word_scan_n271.py` (12 tests): table predicate over
    all 256 bytes (`0x20` and `0x09..0x0D` only → 0); `cmp_byte_base_index_imm8`
    encodings (`41 80 3c 03 00`, `42 80 3c 07 00`) and refusal of RBP base /
    RSP index; register-loop encodings present (`42 88 04 07` store,
    `41 80 3c 03 00` classify, `48 39 d6` cursor/end compare, …), N2.70's
    per-byte store (`46 88 0c 02`) and `LEA r10,[r9-9]` gone; Ring3/kernel
    mocked refusal of every new method + table absent from code/data/rodata and
    images equal to the un-mocked build; execution vs a Python model: empty and
    whitespace-only input, `\t\n\r\v\f` separators, NUL/0x01/0x7F/0x80/0xFF bytes
    as content, all-256-byte input, words ending exactly at the 64 KiB refill
    boundary, 16,000 words across multiple refills, cap exactly full vs one
    content byte beyond (`HTMLK_INPUT_ERROR: OUT_OF_RANGE`, exit 67, stdout
    flushed), exact-cap word at EOF, EOF while skipping with and without
    `eof=` (`HTMLK_INPUT_ERROR: EOF`, exit 67), and cursor hand-off
    `word → line → word`.
  - Updated `HotPathTrimN270Tests.test_stdin_helpers_compare_and_store_through_memory`
    to the N2.71 `read_word` encodings; its `stdin_getc` assertion (`48 3b 35`)
    and the other N2.70 tests are unchanged and pass.
- `python3 scripts/test_native_linux.py` — **ALL NATIVE PROOFS PASS** (49 PASS
  lines).
- `python3 scripts/test_native_fuzz.py` — **PASS** on fresh seeds
  `--cases 500 --seed 20261241` and `--cases 300 --seed 20261242`. Note: the
  random fuzzer's scenes do not generate `<read mode="word">`; the scanner is
  exercised by the dedicated execution tests above and the existing word-read
  tests.
- Dependent modules: `test_target_parity`, `test_algorithm_examples`,
  `test_benchmark_compute`, `test_benchmark_disasm`, `test_benchmark_native` —
  **75 tests OK, 3 skipped**; non-native Linux-backend modules
  (`test_benchmark_linux`, `test_linux_input_loops`, `test_input_ok`,
  `test_linux_unbounded_output`, `test_linux_general_limits`, `test_bytes_type`,
  `test_bytes_ref_params`, `test_evaluation_order`, `test_large_arrays_ref`,
  `test_bool_type`, `test_dx_features`, `test_dx_wave2`) — **197 tests OK,
  1 skipped**; word-read modules `test_compiler_semantics`, `test_read_text`,
  `test_read_arg`, `test_native_io_buffering` — **85 tests OK**.
- Repo checks: `.agents/check_standards.py .` PASS, `scripts/check_docs.py` OK
  (23 docs), `scripts/roadmap.py --check` valid, `scripts/agent_feature_map.py
  validate` 48 features.
- **GitHub CI (PR #513, HEAD `e09e176`): all checks pass** — Full compiler,
  kernel, and site validation (10m31s), test, CodeQL + Analyze, Agent standards
  integrity, Change scope, Dependency review, Gitleaks.
- This docs sync re-ran `tests.test_native_word_scan_n271` (12 tests OK) and
  re-measured the sizes above on `086636c` without gcc/node on PATH; QEMU
  Ring3/kernel boot tests are skipped locally (CI covers them).

### 75.5 Not claimed

- No GCC ratio; no cross-host or kernel/Ring3 timing. The gain is a single-VM
  measurement on the fixed Linux workloads.
- The two-digit print helper, `fizzbuzz`, `bytes-upper-loop` and
  integer-compute code are untouched by this slice.
- The scanner adds +102 B `.text` / +256 B `.data` to any program that emits
  `read_word` (only `wordcount` among the measured workloads); this is a
  deliberate size-for-speed trade.

## 76. N2.72 — one-index memory-operand read-modify-write for static `.bss` word arrays (2026-12-31)

Linux-only change behind the existing `_optimize_operands` gate, so Ring3 and
kernel emission is byte-identical (164/164 `user`/`kernel` example hashes to
`086636c`). The next measured wall-clock bottleneck was the `sieve` workload
(`#503`): its marking inner loop stores
`<store name="composite" index="m / 64" value="composite[m / 64] | (1 << (m % 64))"/>`
into a static `.bss` word array, so the store index and the matching load
inside the value were evaluated — and bounds-guarded — **twice** per marking
step (242.6 M iterations at n = 100,000,000). N2.72 evaluates the index once,
guards it once, and combines the element with one memory-operand ALU
instruction.

### 76.1 What changed (`compiler/native_x86.py`)

- **`_CodeGen._emit_flat_read_modify_write` (Linux gate): one-index
  read-modify-write for a static `.bss` word array.**
  - Fires only for a `<store>` to a static (`.bss`) `u64`/`i64` word array
    whose index is computed and whose value is `a[i] op x` with `op` in
    ADD/OR/AND/XOR/SUB and a matching `ArrayLoadIR` of the **same array**, same
    element type and a structurally identical pure index expression
    (`_pure_scalar_key`, position-free; call-free literal/var/scalar-operator
    trees only).
  - The store index is still evaluated first and guarded once
    (`CMP RAX, length` / `JAE fault_array_bounds`) when the access is
    runtime-checked; a statically proven index emits no guard at all. The
    checked index is copied to a reserved scratch register (R10, then
    R9/R11/R8/RSI/RDI, respecting `frame.homes() | _reserved | _scratch_busy`)
    for the duration of the value lowering.
  - For commutative ops (ADD/OR/AND/XOR, load on either side) the other
    operand is lowered into RAX and the element is combined by one
    memory-operand ALU instruction
    (`alu_r64_indexed_base`: `op rax, [rcx + index*8]`, `03/0B/23/2B/33`,
    ModRM mod=00 + scale-3 SIB) followed by the store
    (`MOV [RCX + index*8], RAX`). For SUB (load on the left only) the load
    goes to RAX, the right side is lowered, then `SUB RAX, src` and store.
  - Per marking step (before → after): 24 instructions → 16 instructions.
    Before: `MOV/SHR/CMP/JAE` (store index) · `PUSH RAX` · `MOV/SHR/CMP/JAE`
    (load index again) · `LEA` · `MOV [rcx+rax*8]` · `MOV R8,RAX` ·
    `PUSH 1/POP RAX` · `MOV RCX,RBX/AND/SHL` · `OR` · `POP RCX` · `LEA RDX` ·
    `MOV [rdx+rcx*8]`. After: `MOV RAX,RBX / SHR RAX,6 / CMP RAX,const /
    JAE fault` (index once, one guard) · `MOV R10,RAX` · value side
    (`PUSH 1/POP RAX`, `MOV/AND/SHL`) · `LEA RCX,[base]` ·
    **`OR RAX,[RCX+R10*8]`** · `MOV [RCX+R10*8],RAX`.
  - Why the single guard is sound: same array binding, same length and a
    structurally identical pure index expression that is call-free, so
    evaluating it once instead of twice is unobservable and yields the same
    value; the store index is still evaluated before the value (evaluation
    order and fault order unchanged); the guarded load cannot fault, and a
    call-free value cannot write the array or clobber the reserved register.
    A statically proven index means the same pure index is in range for both
    accesses.
  - Everything else keeps the previous general path: load on the right of
    SUB, mismatching index expressions, multiply, a call anywhere in the
    index or value, small stack arrays (`length <= 64`), `.data` read-only
    arrays and by-reference arrays. N2.38 still covers the variable-index +
    literal-operand stack-array case.
- **`_pure_scalar_key(expr)`** — position-free structural key for call-free
  scalar expression trees (literal / var / arithmetic, shift, unary,
  convert). Memory reads, calls, comparisons and booleans return `None`.
- **`_Assembler.alu_r64_indexed_base(opcode, dst, base, index)`** —
  `op r64, [base + index*8]` (`03/0B/23/2B/33`, ModRM mod=00 + scale-3 SIB);
  refuses RBP/RSP base and RSP index.

No change to the general paths, helpers, parser, or any other file.

### 76.2 Timing (same VM, one host; single-VM signal, not a certified benchmark)

Method: 5 warmups + **101 ABBA-interleaved paired trials**, child CPU time
(`ru_utime + ru_stime`), stdout sha256 checked against the oracle before
timing (`sieve` → `c3fc390500d8…`, `fizzbuzz` → `95195a65da8d…`,
`bytes-upper-loop` → `72cba03e8ecd…`, `wordcount` → `ea05fa9a3f08…`, identical
for both builds). Ratios are candidate / base pooled median (`n=101`); paired
median is the median of per-pair candidate/base ratios. Base is the N2.71
compiler tree `086636c` (the #515 merge `9b316e8` does not touch
`native_x86.py`). A self-vs-self control (base vs base, 51 pairs) on this VM
was **1.0003** for `sieve` (paired 0.9941) and 1.0010 for `fizzbuzz`.

| workload | base median (IQR) ms | N2.72 median (IQR) ms | ratio | paired median |
| --- | ---: | ---: | ---: | ---: |
| `sieve` (n = 100,000,000) | 373.387 (367.134–379.134) | **302.179** (298.058–307.576) | **0.8093** | 0.8129 |
| `fizzbuzz` (1,000,000 lines) | 5.231 (5.187–5.306) | 5.243 (5.170–5.282) | 1.0023 | 0.9983 |
| `bytes-upper-loop` (64 KiB × 64) | 3.340 (3.280–3.448) | 3.359 (3.274–3.465) | 1.0057 | 1.0062 |
| `wordcount` (22 MiB stdin) | 12.498 (12.309–12.795) | 12.494 (12.309–12.712) | 0.9997 | 0.9999 |
| `compute` control (20M xorshift) | 18.519 (18.340–18.737) | 18.589 (18.361–18.848) | 1.0038 | 1.0015 |

- `sieve` is **1.24× faster** (19 % less CPU time). An independent second
  session (51 pairs) reproduced it: 357.591 → 289.304 ms, ratio 0.8090,
  paired 0.8088.
- The `fizzbuzz`, `bytes-upper-loop`, `wordcount` and `compute` ELF binaries
  are **byte-identical** to the base build (`compile_source` of the same
  sources), so their rows are noise-floor controls only.
- Loop attribution on scratch variants of `sieve` (median of 9): marking phase
  267.7 → 198.8 ms (**−25.7 %**, the new path); counting phase 50.9 → 51.3 ms
  (unchanged, noise).
- The absolute base numbers come from a different session than §75.2's
  (`sieve` was not timed there; `wordcount` 12.498 ms here vs 12.706 ms
  there), so compare ratios within one session only.
- Single-VM signal, not a certified benchmark; no GCC ratio is claimed.

### 76.3 Size (exact bytes; re-measured on `a45e4ec` during the docs sync)

| workload | `.text` base → N2.72 | `.data` base → N2.72 |
| --- | ---: | ---: |
| `sieve` | 1,303 → **1,271 (−32)** | 139 → 139 (0) |
| `fizzbuzz` | 436 → 436 (identical binary) | 251 → 251 |
| `bytes-upper-loop` | 404 → 404 (identical binary) | 16 → 16 |
| `wordcount` | 742 → 742 (identical binary) | 319 → 319 |
| `compute` control | 292 → 292 (identical binary) | 8 → 8 |

- The whole `examples/**` Linux corpus (64 compiled programs; 18
  library/module roots do not compile standalone and are identical error
  entries): `.text` **35,765 → 35,765 (0)**, `.data` **9,432 → 9,432 (0)** —
  no example currently uses the shape, so no other program pays for the code.
  14 `examples/algorithms/` programs: `.text` 9,400 → 9,400 (0), `.data`
  4,294 → 4,294 (0).
- 14 fixed compute kernels (`benchmark_compute.function_bytes`): **unchanged
  1,183 B**.
- Ring3 + kernel example images over `examples/**`: **164/164 sha256
  identical** to `9b316e8` (user and kernel, `compile_user_source` /
  `compile_kernel_source`; 58 compiled images plus 106 identical error
  entries).
- This slice is size-negative for the program that uses it: `sieve` `.text`
  shrinks by 32 B because the removed duplicate index computation, guard,
  PUSH/POP and LEA outweigh the extra `MOV R10,RAX`.

### 76.4 Correctness evidence (PR #516; local sandbox, PR HEAD `dc47e47`)

- `python3 -m unittest discover -s tests -p 'test_native*.py'` — **926 tests
  OK** (7 skipped: QEMU Ring3 opt-ins and optional-tool skips), with host gcc
  via the PR's local static musl wrapper.
  - New `tests/test_native_rw_index_n272.py` (12 tests):
    - `alu_r64_indexed_base` encodings (`4a 0b/03/2b/23/33 04 d1` for RAX op
      `[RCX+R10*8]`, `4a 0b 04 c7` for RDI base / R8 index) and refusal of
      RBP/RSP base and RSP index;
    - `_pure_scalar_key`: equal across differing source positions, different
      for a different literal/op, and `None` for array loads, calls and
      arithmetic over them;
    - generated code for `<store name="a" index="i / 8" value="a[i / 8] | (1 << (i % 8))"/>`
      on a length-128 static array: exactly **one** `CMP RAX, 128` guard,
      `OR RAX, [RCX + R10*8]`, `MOV [RCX + R10*8], RAX`, `MOV R10, RAX`, and
      the old `POP RCX; LEA RDX, [RIP+base]` tail gone; a statically proven
      index emits no guard at all;
    - fallbacks keep the general path (no memory-operand ALU): load on the
      right of SUB, mismatching index, multiply, call in the index;
    - Ring3/kernel: mocked `alu_r64_indexed_base` refusal, images equal to the
      un-mocked build;
    - differential execution against the independent C backend
      (`gcc -std=c11 -O2 -Wall -Wextra -Werror`): ADD/OR/AND/XOR with the load
      on either side, the bitset shift shape (runtime-checked and statically
      proven limits), SUB load-left, i64 elements, `a[i/4] + a[i/4]` and
      `a[i/4] ^ ((i+5) << 3)`, mismatching index, multiply, call in index or
      value, small stack arrays, out-of-range store index
      (`HTMLK_ARRAY_BOUNDS`, exit 66, empty stdout) and a faulting other
      operand (`a[i/4] | a[i*100]`).
- `python3 scripts/test_native_linux.py` — **ALL NATIVE PROOFS PASS** (49 PASS
  lines).
- `python3 scripts/test_native_fuzz.py` — **PASS** on fresh seeds
  `--cases 500 --seed 20261261`, `--cases 300 --seed 20261262`,
  `--cases 400 --seed 20261263` (compared against the C backend; runtime-fault
  agreements included).
- Repo checks: `.agents/check_standards.py .` PASS, `scripts/check_docs.py` OK
  (23 docs), `scripts/roadmap.py --check` valid, `scripts/agent_feature_map.py
  validate` 48 features, `htmlk.py fmt --check benchmarks/linux/sieve.html`
  already formatted.
- **GitHub CI (PR #516, HEAD `dc47e47`): all required checks pass** — Full
  compiler, kernel, and site validation (10m19s), test, CodeQL + Analyze,
  Agent standards integrity, Change scope, Dependency review, Gitleaks.
- This docs sync re-ran `tests.test_native_rw_index_n272` (12 tests OK) and
  re-measured the sizes above on `a45e4ec` without gcc/node on PATH; QEMU
  Ring3/kernel boot tests are skipped locally (CI covers them).

### 76.5 Not claimed

- No GCC ratio; no cross-host or kernel/Ring3 timing. The gain is a single-VM
  measurement on the fixed Linux workloads.
- The counting phase of `sieve` (`composite[k/64] >> (k%64) & 1`), the
  two-digit print helper, `fizzbuzz`, `bytes-upper-loop` and integer-compute
  code are untouched by this slice.
- The optimization covers static `.bss` word arrays only; the same source
  shape on a small stack array (`length <= 64`) or on a `.data` read-only
  array keeps the existing general path.

## 77. Correctness fix — slot-homed in-place update excludes the destination's own slot (PR #518, 2026-12-31)

Linux-only correctness fix with **no size or timing claim** (`compiler/native_x86.py`,
+5/−1). `_CodeGen._emit_scalar_update()` lowers a fault-free 64-bit `<set name="v">`
left chain to in-place steps on `v`'s home; each right operand must be read from the
value `v` had before the statement. The register branch already excluded its own home
(`reg != dst`), but the stack-slot branch accepted any slot operand: with five hotter
top-level scalars filling the callee-saved homes, a slot-homed `v` planned
`(v + 3) - v` as `[("imm", ADD, 3), ("slot", SUB, slot)]` and emitted
`ADD [v], 3; MOV RAX, [v]; SUB [v], RAX` = `(v + 3) - (v + 3)` (0 instead of 3; the
same class for `&`, OR, `^`, `+`, `<<` and `>>`). Pre-existing since N2.34 (PR #374,
`efd170d`); caught by the post-#513 audit fuzzer seed `20261261`, case `675`.

The fix is one condition in `_emit_scalar_update()` —
`if other is not None and other != slot:` — with a four-line comment: a right
operand that names the destination's own slot rejects the in-place plan and keeps
the general load / apply / store lowering, exactly as a register home does.
Non-aliased slot operands (`(v + 3) - w`) still update in place; the other sibling
branches (register home, the N2.59 `("eval", ...)` fallback, literal operands when
allowed, `("xorshift", ...)`, N2.72's `_emit_flat_read_modify_write`, N2.36/N2.38
element updates) were audited for the same missing alias guard and needed no change.

### 77.1 Evidence (PR #518, branch HEAD `8a16c33`; local sandbox without gcc/node)

- New `tests/test_native_slot_alias.py` (12 tests): 4 structural (the repro frame
  keeps `v` in a stack slot while the register counterpart keeps it in a register;
  the fixed code no longer emits the memory-destination `ADD [v], 3` /
  `SUB [v], RAX` sequence; a different slot operand still updates in place) and 8
  C ↔ `--native` parity cases (the two minimal repros, a 23-expression operator
  matrix for slot-homed and register-homed `v`, i64 signed and u32 fallback cases,
  the non-aliased slot operand). 14 assertions fail against unfixed `a45e4ec`; all
  12 pass with the fix. This docs sync re-ran the file on `5a8b7fb`: 4 structural
  tests OK, 8 C-parity tests skipped without gcc (CI covers them).
- PR local: `python3 -m unittest discover -s tests -p 'test_native*.py'` — 938
  tests OK (7 skipped); `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS
  PASS; `python3 scripts/test_native_fuzz.py` — PASS on seeds `20261261`, `20261271`
  and `20261272` (1000 cases each, incl. former mismatch case 675, which now
  matches the C backend byte for byte); `.agents/check_standards.py .` — PASS.
  PR #518 CI: all required checks pass (Full compiler, kernel, and site
  validation, test, CodeQL, Agent standards integrity, Change scope, Dependency
  review, Gitleaks).
- No codegen footprint: the 82-file Linux `examples/**` corpus is identical
  (`.text` 35,765 B / `.data` 9,432 B) and Ring3/kernel 164/164 example hashes are
  identical to `a45e4ec` — no example uses the aliased shape. Programs that do hit
  the bug fall back to the general path for that one `<set>`.

### 77.2 Not claimed

- No performance or size claim: the change only removes a miscompilation of a
  shape absent from every `examples/**` and benchmark program.
- No QEMU Ring3/kernel boot run locally (opt-in; covered by the CI full-validation
  lane).

## 78. Correctness fix — nested array-load index keeps its own bounds check (PR #521, 2026-12-31)

Linux-only correctness fix with **no size or timing claim** (`compiler/native_x86.py`,
`+60/−8`). In the `_proven_array_bounds` pass inside `_optimize_operands`, an array
load used as an index (`a[b[i]]`, `<store name="a" index="b[i]" value="i"/>`) could
lose its own bounds check and have the outer access folded away:

- `_index_range(ArrayLoadIR)` returned `facts[array.id]` — the hull of the values
  stored in that array (0 at declaration, then the union of stored values) — as the
  load's index range without looking at the load's own index. When that hull was a
  single point (e.g. 0), `prove()`'s literal fold replaced the whole index expression
  with `LiteralIR`, so the `b[i]` load and its bounds guard disappeared with it.
- The `MOD`/`AND`/`SHR` branches of `_index_range` answered without inspecting the
  left operand at all (`x % 1` → `(0,0)`, `x & 0` → `(0,0)`, `x >> 64` → `(0,0)`,
  unsigned `x >> s` over an unknown `x`), so the same fold erased a faulting `b[i]`.

`_index_range` now answers only when the expression itself is proven to evaluate
without a fault:

- `ArrayLoadIR` returns its value hull only when the array has a known length (not a
  by-reference view) and the load's index range is proven inside `0..length-1`;
  otherwise `None`, so the load keeps its runtime guard and no outer fold happens.
- New helper `_index_total(expr, facts)` accepts literals, variables, struct fields,
  conversions, unary/comparison/boolean nodes, `/` and `%` whose divisor is pinned to
  one nonzero value, and array loads proven inside their array; `CallIR` is never
  total.
- `MOD`/`AND` answer only when the left operand is `_index_total`; unsigned `SHR`
  over an unknown left and overshift (`shift >= width`) also require
  `_index_total(left)`.

Safe removals are kept and pinned by tests: `a[b[i]]` inside `for i from 0 to 19`
still folds to `a[0]` with 0 guards; `a[q[0]]` (hull 0..3) drops only the outer guard;
`a[n % 8]`, `a[n & 7]`, `a[n >> 61]` and `~i & 63` keep 0 guards.

### 78.1 Evidence (PR #521, merged `b6b15fa`; base `5a8b7fb`)

- On base `5a8b7fb`, with `b:u64[20]`, `a:u64[128]` and a loop `i < n` (n=60),
  `--native` printed 60 lines and exited 0 for `<print value="a[b[i]]"/>`,
  `<store name="a" index="b[i]" value="i"/>` (storing 59 at `a[0]`),
  `a[(b[i] + 1) * 2]`, `a[b[i] % 1]`, `a[b[i] & 0]`, `a[b[i] >> 64]` and
  `a[b[i] >> 60]`, while generated C (gcc -O2) printed 20 lines and exited 66
  `HTMLK_ARRAY_BOUNDS`. The fixed backend exits 66 with the same 20 lines and matches
  C for n=20 (all indexes inside `b`, exit 0). The `let`/`set` path (`let x = b[i] + 1`)
  already exited 66 on base but had its `a[x]` guard folded; it keeps the guard now.
- New `tests/test_native_nested_index_bounds.py` (16 tests): the `_index_range`
  contract (hull only inside the array, inside/outside boundaries, by-ref view,
  two-level nesting, MOD/AND/SHR left-total requirement, zero/unknown divisor
  rejection), guard counts and rewritten IR (unproven `a[b[i]]`, store, composite
  expressions and `let`/`set` paths keep 2 guards; a proven `for` loop has 0 guards
  and index `LiteralIR(0)`/STATIC_IN_RANGE; `a[q[0]]` drops only the outer guard),
  and C ↔ `--native` differential runs (exit 66 + `HTMLK_ARRAY_BOUNDS` and 20 stdout
  lines at i=20, n=20 safe run exit 0, five composite forms, `let` path, values
  190..0, pass disabled faults). 8 tests fail on unfixed `5a8b7fb`; 16/16 OK after.
- PR local: `python3 -m unittest discover -s tests -p 'test_native*.py'` — 954 tests
  OK (7 skipped); `scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS;
  `scripts/test_native_fuzz.py` — PASS on fresh seeds `2026123101`–`2026123103`
  (3 × 1,200 cases, 0 refused, runtime faults 287/273/249 agreed by both backends);
  Ring3/kernel 164/164 example hashes identical to `5a8b7fb` (the pass runs only
  inside Linux `_optimize_operands`); `.agents/check_standards.py .` PASS,
  `scripts/check_docs.py` OK, `scripts/agent_feature_map.py validate` 48 features.
- PR #521 CI: all required checks pass (`test`, Full compiler/kernel/site validation,
  CodeQL, Agent standards integrity, Change scope, Dependency review, Gitleaks).
- This docs sync re-ran `tests/test_native_nested_index_bounds.py` on `2df173e`: 16
  tests OK without gcc on PATH (the parity tests then run the native binary's own
  exit/stdout/stderr assertions and skip only the gcc C-oracle comparison; CI covers
  the C side).

### 78.2 Not claimed

- No performance or size claim: the fix only restores a missing bounds check on
  programs whose nested array-load index can leave the array.
- No QEMU Ring3/kernel boot run locally (the pass is Linux-only; covered by the CI
  full-validation lane).

## 79. N2.73 — drop the redundant shift-count mask on bounded `u64` shifts (2026-12-31)

Linux-only measured speedup that also shrinks the one example using the shape
(`compiler/native_x86.py`, `+29/−0`; PR #523, merged `0511564`). `SHL/SHR r64, CL`
already reads only the low six bits of CL, so a 64-bit shift whose count is
`x % 64` or `x & 63` needs no mask instruction to build that count: loading `x`
straight into RCX shifts by the same amount. The sieve loops now emit
`MOV RCX, k` / `SHL RAX, CL` instead of `MOV RCX, k` / `AND RCX, 0x3F` /
`SHL RAX, CL`.

- Where: `_CodeGen._emit_binary`, behind the Linux-only `_optimize_operands` gate.
  After the shift's left side is evaluated into RAX, the elision applies when the
  shift is `SHL`/`SHR` with a 64-bit result (`expr.type.width == 64`), its count
  is a `Type.U64` `x % 64` or `x & 63` with literal 64 / 63, `id(expr)` is in
  `_bounded_shifts` (count proven below 64, so the language's overshift-to-zero
  rule cannot fire), and `x` is a leaf (single non-faulting load, not forwarded):
  `x` is loaded into RCX via `_emit_leaf` and `_emit_shift(expr)` +
  `_normalize_binary(expr)` run unchanged, skipping the count's mask.
- Soundness boundaries:
  - **64-bit shift width only** — a 32-bit shift masks CL to 5 bits and needs
    `count >= 32 -> 0`, which its mask and guard still handle.
  - **Count type `Type.U64` only** — a signed `x % 64` can be negative, and the
    checker also rejects signed shift counts (`bitwise operations require
    unsigned integers`).
  - **`_bounded_shifts` required** — without the proof `_emit_shift` falls back
    to its runtime `CMP RCX, 64` / `JAE zero` check, which reads RCX unmasked;
    the elision would turn `x >= 64` into zero.
  - **Leaf only** — the left side has already been evaluated and a leaf is one
    non-faulting load, so evaluation order, faults and calls are unchanged.
    Runtime-checked array loads (`a[i] % 64`) and calls (`bump(x) % 64`) keep the
    general path (bounds fault exit 66 / call result preserved).
  - Ring3 and kernel builds leave `_optimize_operands` off and `_bounded_shifts`
    empty — byte-identical.
- Rejected candidates from the post-#519 audit, same hardware: `BTS` for the
  marking update (+16.4 ms full, +5.5 %), register `BT` for counting (tie ±3 %),
  memory `BT` (+45 %).

### 79.1 Evidence (PR #523, merged `0511564`; base `b6b15fa`)

- Timing: same VM (4-vCPU EPYC sandbox), 5 warmups + **101 ABBA-interleaved paired
  trials**, child CPU time (`ru_utime + ru_stime`), stdout sha256 checked against
  the oracle before timing (`sieve` → `c3fc390500d8…` = `5761455\n279209790387276\n`,
  `fizzbuzz` → `95195a65da8d…`, `bytes-upper-loop` → `72cba03e8ecd…`, `wordcount`
  → `ea05fa9a3f08…`, `compute` → `3746beb60a15…`, identical for both builds).
  `sieve` (n = 100,000,000) 292.280 (287.608–297.048) → **285.560
  (282.255–290.712) ms**, ratio **0.9770**, paired median **0.9829** (−6.72 ms,
  −2.3 % CPU time), consistent with the audit's prototype-B sessions (306.0 →
  299.7 ms, ratio 0.977, paired −7.2 ms; second session −10.4 ms). `fizzbuzz`
  5.294 → 5.290 (0.9992), `bytes-upper-loop` 3.444 → 3.459 (1.0044), `wordcount`
  13.023 → 12.884 (0.9893) and `compute` control 18.560 → 18.558 (0.9999) are
  byte-identical ELF noise-floor controls. Single-VM signal, not a certified
  benchmark; no GCC ratio is claimed.
- Size: `sieve` `.text` 1,271 → **1,251 B** (−20; three `AND RCX, 0x3F` sites at
  4 B each plus 8 B of branch relaxation), `.data` 139 B unchanged; `fizzbuzz`
  436/251, `bytes-upper-loop` 404/16, `wordcount` 742/319 and `compute` control
  292/8 are identical. `examples/algorithms/bitset-sieve.html` is the one example
  using the shape: `.text` **499 → 491 B** (−8), `.data` 208 B unchanged; 14
  `examples/algorithms/` programs `.text` 9,400 → 9,392 B (−8), `.data` 4,294 B;
  whole 64-program Linux `examples/**` corpus `.text` 35,765 → 35,757 B (−8),
  `.data` 9,432 B; 14 fixed compute kernels (`benchmark_compute.function_bytes`)
  unchanged at 1,183 B. Ring3 + kernel example images over `examples/**`:
  **164/164 sha256 identical** to `b6b15fa` (user: 35 compiled hashes + 47
  identical errors; kernel: 23 + 59).
- New `tests/test_native_shift_mask_n273.py` — **16 tests** (7 encoding, 9
  C ↔ `--native` parity): no `AND r64, 0x3F` and `SHL/SHR RAX, CL` kept for
  `x % 64` and `x & 63`; a count bound to a variable first keeps its mask; a
  sieve-shaped bitset loop drops both masks; `x % 32` keeps `AND RCX, 0x1F`;
  `u32` counts keep `AND 0x3F`; signed `i64` shift count rejected by the checker;
  with the boundedness pass patched off the mask stays and `x = 0, 5, 63, 64,
  65, 100` still shift by `x % 64`; Ring3/kernel builds never call the Linux
  leaf load; C ↔ `--native` boundary parity for `0, 1, 5, 31, 32, 63, 64, 65,
  100, 127, 128, 1000, 2^64−1`; sieve-shaped loop (n = 200, 1000); `u32`
  overshift (`x = 40` → 0); `x % 32`, `x % 65`, `x & 64` overshift; signed
  `i64 % 64` cast to `u64`; faulting `a[i] % 64` / `a[i] & 63` (exit 66,
  `HTMLK_ARRAY_BOUNDS`, marker compared to C); faulting left operand
  `a[i] << (i % 64)`; calling count `bump(x) % 64` keeps the call result;
  `benchmarks/linux/sieve.html` builds without the mask and n = 1000 →
  `168\n76127\n`.
- PR local: `PATH=/workspace/gcctool/bin:$PATH python3 -m unittest discover -s
  tests -p 'test_native*.py'` — **970 tests OK (skipped=7)**;
  `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS;
  `python3 scripts/test_native_fuzz.py --cases 1000` on fresh seeds `20261291`,
  `20261292`, `20261293` — PASS (1000 compared each, 0 refused, 220/219/228
  runtime-fault agreements); `python3 -m unittest tests.test_bitset_rle_examples`
  — 6 tests OK (2 skipped without the CI gcc sanitizer toolchain);
  `.agents/check_standards.py .` — PASS.
- PR #523 CI: all required checks pass (`test`, Full compiler/kernel/site
  validation, CodeQL, Agent standards integrity, Change scope, Dependency
  review, Gitleaks).
- This docs sync re-ran `tests/test_native_shift_mask_n273.py` on `0511564`
  (16 tests OK with gcc on PATH), `test_native*.py` (970 tests OK, skipped=7)
  and re-measured the sizes above (`sieve` 1,251/139 B, `bitset-sieve` 491/208 B,
  14 algorithm programs 9,392/4,294 B, 64-program Linux corpus 35,757/9,432 B).

### 79.2 Not claimed

- No GCC ratio; the timing is a single-VM signal on `sieve` only.
- No kernel/Ring3 timing; those builds are byte-identical.
- No size or timing change for programs without a bounded 64-bit `x % 64` /
  `x & 63` shift count (`fizzbuzz`, `bytes-upper-loop`, `wordcount` and
  `compute` binaries are identical).

## 80. N2.74 — branchless bit-tested counter/accumulator increments (2026-12-31)

Linux-only measured speedup that costs 6 B of `.text` on the one program using
the shape (`compiler/native_x86.py`, `+109/−0`; PR #528, merged `94d840e`).
The sieve counting loop tests one bitset bit and conditionally runs
`<set name="count" value="count + 1"/><set name="sum" value="sum + k"/>`.
Roughly 1 in 17 iterations is a prime (bit clear), so the `JNE` guard is a
data-dependent branch the predictor cannot learn. The tested low bit now
becomes a 0/−1 mask in RAX and both updates are unconditional ALU work:
`AND RAX, 1` / `DEC RAX` (or `NEG RAX`) / `SUB A, RAX` / `AND RAX, V` /
`ADD B, RAX` — no conditional branch in the body.

- Where: `_CodeGen._emit_cond_increment_pair` plus the `_single_bit_test_source`
  helper, called from the `<if>` dispatch right after `_emit_cond_increment`,
  behind the Linux-only `_optimize_operands` gate.
- Rule: fires only for an `else`-less body of exactly two `SetIR`s: first
  `A = A + 1`, second `B = B + V`, where A and B are distinct 64-bit
  (`u64`/`i64`) bindings that both live in register homes, V is a fault-free
  leaf (`_homed_operand` or `_is_leaf`), and the test is a single-bit
  comparison: `(x & 1)` or unsigned `x % 2`, compared `== 0`, `!= 0`, `== 1`
  or `!= 1` (the mask-1 forms `_emit_masked_test` turns into one TEST).
- Soundness boundaries:
  - The tested expression `x` is evaluated exactly once, first, through
    `_emit_expr`, so a runtime-checked array access still faults at the same
    point (exit 66 `HTMLK_ARRAY_BOUNDS`); `AND RAX, 1` then isolates the bit.
  - For conditions that hold when the bit is clear, `DEC RAX` maps 0 → −1 and
    1 → 0; for conditions that hold when it is set, `NEG RAX` maps 1 → −1 and
    0 → 0. With the mask in RAX, `SUB A, RAX` adds one exactly when the mask
    is −1, `AND RAX, V` turns the mask into V or 0, and `ADD B, RAX`
    accumulates it. Register homes mean the updates are pure register
    arithmetic with no store or fault; V is read after A's update, matching
    source order.
  - Everything else keeps the previous branch lowering: same binding twice,
    swapped order, `A + 2`, `B - V`, `B + V + const`, three statements,
    multi-bit masks (`& 3`), plain equality (`x == 0`), `u32` bindings,
    slot-homed bindings, calling or runtime-checked-array V, an `<else>` arm,
    and boolean (`and`/`or`) conditions. `fizzbuzz`, `bytes-upper-loop`,
    `wordcount` and `compute` binaries stay byte-identical.
  - Ring3 and kernel builds leave `_optimize_operands` off, so the lowering
    never runs there — byte-identical images.
- Evaluated alternative, not adopted: a generic `_emit_compare_operands` +
  `SETcc` + `AND` 0/1 flag path for any `CompareIR` condition. On the same VM
  (51 pairs) it measured `sieve` 289.893 → 266.655 ms (ratio 0.9198, paired
  0.9208) against 0.8755 / 0.8796 for the single-bit mask form (7 vs 5
  instructions per iteration), and it also changed `wordcount`'s binary
  (742 → 753 B).

### 80.1 Evidence (PR #528, merged `94d840e`; base `db5e6ff`, N2.73 code base `0511564`)

- Timing: same VM (4-vCPU EPYC 9R45 sandbox, `taskset -c 0`), 5 warmups +
  **101 ABBA-interleaved paired trials**, child CPU time (`ru_utime + ru_stime`),
  stdout sha256 checked against the oracle before timing (`sieve` →
  `c3fc390500d8…` = `5761455\n279209790387276\n`, `fizzbuzz` →
  `95195a65da8d…`, `bytes-upper-loop` → `72cba03e8ecd…`, `wordcount` →
  `ea05fa9a3f08…`, `compute` → `3746beb60a15…`, identical for both builds).
  `sieve` (n = 100,000,000) 294.342 (287.935–300.672) → **257.704
  (253.390–263.346) ms**, ratio **0.8755**, paired median **0.8796**,
  **−36.6 ms (−12.4 % CPU time, 1.14× faster)**. A second session (51 pairs)
  reproduced it: 288.041 → 251.981 ms, ratio 0.8748, paired 0.8783. A
  base-vs-base self control (51 pairs, sieve) measured ratio 1.0043, paired
  1.0006. `fizzbuzz` 5.462 → 5.479 (1.0031), `bytes-upper-loop` 3.589 → 3.568
  (0.9941), `wordcount` 13.620 → 13.739 (1.0087) and `compute` control 18.855
  → 18.821 (0.9982) are byte-identical ELF noise-floor controls. Single-VM
  signal, not a certified benchmark; no GCC ratio is claimed.
- Size: `sieve` `.text` 1,251 → **1,257 B** (+6), `.data` 139 B unchanged
  (the old `TEST AL,1 / JNE / INC / ADD` is 10 B, the new `AND RAX,1 /
  DEC RAX / SUB r14,RAX / AND RAX,r12 / ADD r15,RAX` is 16 B); `fizzbuzz`
  436/251, `bytes-upper-loop` 404/16, `wordcount` 742/319 and `compute`
  control 292/8 are identical. Whole 64-program Linux `examples/**` corpus
  (18 non-standalone library/module roots are identical error entries):
  `.text` **35,757 B** / `.data` **9,432 B**, every program byte-identical;
  14 `examples/algorithms/` programs `.text` 9,392 B / `.data` 4,294 B;
  14 `benchmarks/compute/` programs `.text` 4,814 B, every binary identical.
  Ring3 + kernel example images over `examples/**`: **164/164 sha256
  identical** to the N2.73 code base `0511564` (user: 35 compiled hashes + 47
  identical errors; kernel: 23 + 59).
- New `tests/test_native_bit_count_n274.py` — **16 tests** (4 encoding, 3
  eligibility negatives, 9 C ↔ `--native` parity): every accepted form
  (`& 1`/`% 2` × `== 0`, `!= 0`, `== 1`, `!= 1`) emits `AND RAX, 1` and uses
  `DEC RAX` for bit-clear conditions / `NEG RAX` for bit-set conditions; the
  lowering removes exactly one conditional branch; a call-free function with
  caller-saved homes takes it too; the negatives (same binding twice, swapped
  order, `count + 2`, `sum - k`, chained delta, three statements, `& 3` mask,
  plain equality, `u32` counter, `u32` accumulator, calling delta,
  runtime-checked array delta, `<else>` arm, stack-slot bindings under
  register pressure, boolean (`and`) condition) keep the ordinary branch;
  Ring3/kernel sources never take the lowering and their images are
  byte-identical with it disabled; C ↔ `--native` parity covers all seven bit
  forms over bits 0–63, a sieve-shaped counting loop (n = 0, 1, 64, 70, 128),
  `i64` bindings with negative delta and `i64::MIN`, delta kinds,
  `benchmarks/linux/sieve.html` n = 1000 → `168\n76127\n` and n = 10000 →
  `1229\n5736396\n`, a faulting condition (`bits[128]`, exit 66,
  `HTMLK_ARRAY_BOUNDS`, compared to C), a calling tested value `pick(k) & 1`,
  fallback shapes, and an injected wrong-direction mask the oracle rejects.
- PR local: `PATH=/workspace/gcctool/bin:$PATH python3 -m unittest discover -s
  tests -p 'test_native*.py'` — **986 tests OK (skipped=7)**;
  `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS (49 PASS
  lines); `python3 scripts/test_native_fuzz.py --cases 1000` on fresh seeds
  `20261294`, `20261295`, `20261296` — PASS (1000 compared each, 0 refused,
  230/244/223 runtime-fault agreements); `python3 -m unittest
  tests.test_benchmark_linux tests.test_benchmark_compute` — 25 tests OK
  (skipped=4); `.agents/check_standards.py .` — PASS.
- PR #528 CI: all required checks pass (`test`, Full compiler/kernel/site
  validation, CodeQL, Agent standards integrity, Change scope, Dependency
  review, Gitleaks; docs/site/Sourcery lanes skipped, cubic neutral).
- This docs sync re-measured on `94d840e` (with gcc on PATH): `sieve` `.text`
  1,251 → 1,257 B / `.data` 139 B; 64-program Linux `examples/**` corpus
  35,757 / 9,432 B (64 compiled, 18 identical errors); 14 algorithm programs
  9,392 / 4,294 B; 14 compute kernels 1,183 B; and re-ran
  `tests/test_native_bit_count_n274.py` (16 tests OK) and `test_native*.py`
  (986 tests OK, skipped=7).

### 80.2 Not claimed

- No GCC ratio; the timing is a single-VM signal on `sieve`.
- No kernel/Ring3 timing; those builds are byte-identical.
- The lowering covers only the two-assignment `A = A + 1` then `B = B + V`
  shape on a single-bit test; swapped order, a different increment or a
  general comparison keeps the existing branch lowering. No change to the
  marking loop (`composite[m / 64] | (1 << (m % 64))`), `fizzbuzz`,
  `bytes-upper-loop`, `wordcount` or integer-compute code.

## 81. Correctness fix — keep a select condition's reads live in dead-store elimination (PR #532, 2027-01-01)

Linux-only correctness fix with **no size or timing claim** (`compiler/native_x86.py`,
`+8/−3`; PR #532, merged `a5f58a3`, base `a851782`). In the Linux-only dead-store
elimination pass, `_dead_scalar_stores().scan()` treats an `<if>` whose two arms
both overwrite the same scalar (the N2.51 select shape, `_select_overwritten_binding`)
as killing that binding's earlier value unless an arm value reads it. The condition
is evaluated before either arm writes, but the `IfIR` select branch did not include
`reads(node.test)` in its liveness set (introduced in `6f531d2`, N2.53 / PR #422), so
a pure `<set>`/`<let>` to that binding right before the select was classified dead,
never emitted, and the branch tested a stale value.

Minimal repro — `a = a + 1; if a == 2 then a = 10 else a = 20`: with input `1`
`--native` printed `20` while the generated-C oracle printed `10` (input `2`: native
`10`, C `20`):

```html
<program><main>
<input name="a" type="u64"/>
<set name="a" value="a + 1"/>
<if test="a == 2"><set name="a" value="10"/><else><set name="a" value="20"/></else></if>
<print value="a"/>
</main></program>
```

Found by the post-#523 audit as fuzz seed `20270104` case 20 (that seed on unpatched
`0511564` had 1 mismatch; 0 after the fix) and reproduced with the audit's minimal
repro, a `repeat times=1` variant (native `0` vs C `1020`) and the original
2,484-byte mismatch program.

The fix adds `reads(node.test)` to the select branch's liveness set —
`live = ((set(universe) - {key}) | value_reads | reads(node.test))` — with a comment
that the condition runs before either arm writes. The other `_dead_scalar_stores()`
branches were audited read-only and needed no change: the select shortcut was the
only branch that narrowed liveness; every other branch is conservative
(`set(universe)`), and `note_reads` already covers `IfIR.test`/`WhileIR.test` and the
`RepeatIR` index. The pass runs only on the Linux target (`_optimize_operands` is off
for Ring3 and kernel), so those images are unaffected, and keeping one more store
live cannot make a live store dead. Rollback: revert this single commit.

### 81.1 Evidence (PR #532, merged `a5f58a3`; base `a851782`)

- New `tests/test_native_dead_store_if_test.py` — **11 tests**: the IR contract (the
  select shortcut is taken for each shape, the prior store is not in
  `_dead_scalar_stores`, the minimal repro compiles byte-identically to a
  dead-store-disabled build); C ↔ native and pass-enabled ↔ pass-disabled parity
  for the minimal repro (inputs `0`–`3`), `<let>` and `<let>`+`<set>` variants,
  `repeat` (1 and 3 iterations, the fuzz minimal form), `while`, function body,
  nested `<if>`, `<elseif>` chain and body, compound test `(a & 3) == 2` and `u32`;
  positive controls (a select whose test reads a different binding still removes
  the preceding dead store and is smaller than pass-disabled; an arm-value read
  still keeps the prior store). The file fails **46** subtest assertions on
  unpatched `94d840e` and passes with the fix.
- Fuzz: `python3 scripts/test_native_fuzz.py --seed 20270104 --cases 1200` —
  **PASS** (1,200 compared, 0 refused, 266 runtime-fault agreements, 0 mismatch);
  `--seed 20270105 --cases 1000` and `--seed 20270106 --cases 1000` — **PASS**
  (2,000/2,000 compared, 213/223 runtime-fault agreements, 0 mismatch).
- PR local: `python3 -m unittest tests/test_native*.py` (4 shards) — **997 tests
  OK (skipped=7)**, including the 11 new tests; `python3 scripts/test_native_linux.py`
  — ALL NATIVE PROOFS PASS; `.agents/check_standards.py .` PASS;
  `scripts/agent_feature_map.py validate` (48 features), `scripts/roadmap.py --check`
  (7 milestones) and `scripts/check_docs.py` (23 documents) all OK.
- PR #532 CI (exact head `ff77779`, run
  [53002179654](https://github.com/Eun-si123/html-kernel-os/actions/runs/53002179654)):
  **Full compiler, kernel, and site validation — pass (10m47s)**; Agent standards
  integrity, CodeQL, Gitleaks, Dependency review and Change scope pass; docs-only
  and site-only lanes and third-party review bots skipped as not applicable.
- QEMU boot evidence: NOT RUN locally (the CI full-validation lane runs
  `scripts/test_native_kernel.py` / `scripts/test_native_ring3.py`). Physical hardware
  and browser evidence: NOT RUN.

### 81.2 Not claimed

- No performance or size claim: the fix only restores one liveness read and can
  only keep stores the pass previously dropped by mistake.
- No QEMU Ring3/kernel boot run locally (the pass is Linux-only; covered by the CI
  full-validation lane).

## 82. N2.75 — absolute-addressed static `.bss` word indexing and shift-base trim (2027-01-01)

Linux-only measured speedup that also shrinks `sieve` and the Linux corpus
(`compiler/native_x86.py`, `+129/−28`; PR #537, merged `78dfe62`, base
`d8531ed`, N2.74 code base `b76c761`). The fixed-address Linux ELF image
(`ELF_BASE = 0x00400000`) can name a static `.bss` word-array element as
`[index*8 + abs32]` with no base register, and a bounded shift's small literal
base is materialised with one `MOV r32, imm32`.

- Where: `_Assembler._absbss_operand`, `mov_load_indexed_abs_bss`,
  `mov_store_indexed_abs_bss` and `alu_r64_indexed_abs_bss_rm` (with the new
  `_ALU_RMW` r/m,r opcode table), backed by a new `absbss32` fixup;
  `_emit_flat_load` / `_emit_flat_store`; `_emit_flat_read_modify_write` (the
  N2.72 path); and `_Assembler.mov_r32_imm` — all behind the Linux-only
  `_optimize_operands` gate.
- `absbss32` resolves only when the fixed-address Linux `.bss` segment is
  present (`bss_offset` is not None) and only for a sign-extended 32-bit
  displacement (`0 <= addr < 2**31`); Ring3/kernel builds raise
  `NativeBackendError` rather than mis-encode, and a future image above that
  bound is rejected.
- `_emit_flat_load` / `_emit_flat_store`: a static `.bss` word array under
  `_optimize_operands` loads/stores through the absolute SIB form, replacing
  `LEA RCX, [RIP+bss]` + `MOV [RCX+index*8]` (two instructions) with one
  8-byte instruction. By-reference arrays keep their pointer-base path;
  Ring3/kernel keep the old path.
- `_emit_flat_read_modify_write`: a leaf index expression is computed straight
  into the reserved scratch register with `_emit_leaf_binary` (no `MOV R10,RAX`
  copy) and the bounds guard checks that register (`CMP R10, len`); the SUB arm
  uses the absolute load/store; commutative ops update the element in place
  with one `OR/ADD/AND/XOR [index*8+abs32], RAX` read-modify-write instead of
  `base LEA + OR RAX,[RCX+idx*8] + MOV [RCX+idx*8],RAX`.
- Bounded variable shifts (`x % 64` / `x & 63` leaf counts): a small literal
  shift base (`1..127`) is materialised with one `MOV r32, imm32` uop
  (`mov_r32_imm`) instead of the compact `PUSH imm8; POP r64` pair (two stack
  uops). The `_is_forwarded_leaf` check remains after the left side is
  emitted, so forward-fact semantics are untouched; other shift shapes
  (variable count, `>>`, 32-bit count, zero/wide bases) keep their existing
  encoding.
- Evaluated, not adopted: 16-byte loop-head alignment (`sieve` 31 pairs: ratio
  1.0119, paired 1.0104 — slower here; reverted).

### 82.1 Evidence (PR #537, merged `78dfe62`; base `d8531ed`, N2.74 code base `b76c761`)

- Timing: same VM (4-vCPU EPYC sandbox), 5 warmups + **101 ABBA-interleaved
  paired trials**, child CPU time (`ru_utime + ru_stime`), stdout sha256
  checked against the oracle before timing (`sieve` → `c3fc390500d8…` =
  `5761455\n279209790387276\n`, `fizzbuzz` → `95195a65da8d…`,
  `bytes-upper-loop` → `72cba03e8ecd…`, `wordcount` → `ea05fa9a3f08…`,
  `compute` → `3746beb60a15…`; identical for both builds, rc=0). Ratio =
  candidate / base median; paired median = median of per-pair candidate/base
  ratios; base = the N2.74 code base `b76c761` (the later #535 IR-only commit
  changes no generated bytes).

| workload | base median (IQR) ms | this PR median (IQR) ms | ratio | paired median |
|---|---:|---:|---:|---:|
| `sieve` (n = 100,000,000) | 268.142 (265.543–274.899) | **230.744 (226.667–236.319)** | **0.8605** | 0.8572 |
| `fizzbuzz` (1,000,000 lines) | 5.733 (5.633–5.850) | 5.737 (5.612–5.840) | 1.0007 | 0.9991 |
| `bytes-upper-loop` (64 KiB × 64) | 3.728 (3.634–3.814) | 3.715 (3.606–3.836) | 0.9965 | 0.9907 |
| `wordcount` (22 MiB stdin) | 12.817 (12.620–13.027) | 12.882 (12.668–13.118) | 1.0051 | 1.0064 |
| `compute` control (20M xorshift) | 19.848 (19.493–20.157) | 19.852 (19.585–20.150) | 1.0002 | 0.9974 |

  **`sieve` is 1.16× faster (−13.9 %, 37.4 ms less CPU time; ratio 0.8605,
  paired 0.8572).** A second session (51 pairs) reproduced it: 267.689 →
  228.301 ms, ratio 0.8529, paired 0.8485. A base-vs-base self control (31
  pairs) measured ratio 1.0026, paired 0.9993. `fizzbuzz`,
  `bytes-upper-loop`, `wordcount` and `compute` ELF binaries are
  **byte-identical** to the base build, so those rows are noise-floor controls
  only. Scratch loop attribution (marking-only / counting-only probes, median
  of 15): marking 211.98 → 178.12 ms, counting 66.47 → 60.82 ms. The `sieve`
  marking loop drops from 15 to 11 instructions per iteration (index computed
  straight into R10 with no RAX copy, guard on R10, `MOV EAX,1` instead of
  `PUSH/POP`, one `OR [R10*8+abs32],RAX` instead of base LEA + load-form OR +
  separate store; 53 → 47 bytes) and the counting loop drops from 16 to 15
  (absolute-addressed load replaces LEA+MOV). Marking and counting loop
  bodies are the only code that differs in `sieve`. Single-VM signal, not a
  certified benchmark; no GCC ratio is claimed.
- Size: `sieve` `.text` 1,257 → **1,243 B** (−14), `.data` 139 B unchanged;
  `fizzbuzz` 436/251, `bytes-upper-loop` 404/16, `wordcount` 742/319 and
  `compute` control 292/8 are identical binaries. 14 `examples/algorithms/`
  programs `.text` 9,392 → **9,394 B** (+2), `.data` 4,294 B unchanged;
  14 `benchmarks/compute/` programs `.text` 4,814 B / `.data` 131 B; whole
  64-program Linux `examples/**` corpus `.text` 35,757 → **35,747 B** (−10),
  `.data` 9,432 B. Only three corpus programs change:
  `examples/algorithms/bitset-sieve.html` 491 → 493 B (+2, the literal shift
  base on a stack-array bounded shift), `examples/quicksort-input.html`
  1,833 → 1,827 B (−6), `examples/sort-input.html` 1,776 → 1,770 B (−6);
  every other compiled program is byte-identical. Ring3 + kernel example
  images over `examples/**`: **164/164 sha256 identical** to the N2.74 code
  base `b76c761` (user: 35 compiled hashes + 47 identical errors; kernel: 23
  compiled hashes + 59 identical errors; 0 diffs).
- Correctness: new `tests/test_native_bss_abs_index_n275.py` — **15 tests**:
  `mov_r32_imm` encodings and range rejection; absolute-SIB load/store/RMW
  encodings with R10 index (RSP index rejected); `absbss32` fixup resolves
  `0x400000 + bss_offset + offset`, rejects ≥ 2**31 and non-Linux images
  (`bss_offset` absent); bounded-shift literal base emits `MOV EAX,1` /
  `MOV EAX,3` and no `PUSH/POP` while variable count, `>>` and 32-bit count
  keep `PUSH/POP`; flat load/store take the absolute-SIB helpers (spy counts)
  for all three store value shapes; by-reference arrays keep the pointer-base
  load/store and never call the absolute helpers; Ring3/kernel compile
  identical images with all new helpers mocked to refuse; C ↔ `--native`
  parity for static array loads/stores/bounds faults (exit 66
  `HTMLK_ARRAY_BOUNDS`), i64 arrays with negatives and SUB RMW, bounded-shift
  literal bases across edge counts (0, 1, 63, 64, 65, 127, 128, 2^32, 2^64−1),
  `benchmarks/linux/sieve.html` n=1000/10000 (`168\n76127\n` for n=1000), and
  `examples/quicksort-input.html` / `examples/sort-input.html`. Updated
  `tests/test_native_rw_index_n272.py` — **12 tests**: pins the N2.75
  encoding (guard on the index scratch `CMP R10,128`, `MOV R10,R12` +
  `SHR R10,3`, `OR [R10*8+abs32],RAX` single RMW, no `MOV R10,RAX`, no
  separate store, no base-register OR form), the SUB arm's absolute
  load/store, the static-index no-guard case, and the Ring3/kernel mock
  updated to refuse the new helpers; all original predicate/oracle/C-parity
  cases are retained.
- PR local: `PATH=/workspace/gcctool/bin:$PATH python3 -m unittest discover -s
  tests -p 'test_native*.py'` — **1,012 tests OK (skipped=7)**;
  `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS (49 PASS
  lines); `python3 scripts/test_native_fuzz.py --cases 1000` on fresh seeds
  `20270107`, `20270108`, `20270109` — PASS (1000 compared each, 0 refused,
  227/209/244 runtime-fault agreements); `tests.test_benchmark_linux
  tests.test_benchmark_compute` 25 tests OK (skipped=4);
  `tests.test_dx_features` 22 tests OK; `tests.test_large_arrays_ref` 23
  tests OK; `.agents/check_standards.py .` PASS.
- PR #537 CI: all required checks pass (`test`, Full compiler/kernel/site
  validation, CodeQL, Agent standards integrity, Change scope, Dependency
  review, Gitleaks; docs/site/Sourcery lanes skipped, cubic neutral).
- This docs sync re-measured on `46e419b` (with gcc on PATH): `sieve` `.text`
  1,243 B / `.data` 139 B; `fizzbuzz` 436/251, `bytes-upper-loop` 404/16,
  `wordcount` 742/319, `compute` control 292/8; 64-program Linux `examples/**`
  corpus 35,747 B / 9,432 B (64 compiled, 18 identical errors); 14 algorithm
  programs 9,394 B / 4,294 B; 14 compute kernels 4,814 B / 131 B; Ring3/kernel
  164/164 hashes identical to the N2.74 code base; and re-ran
  `tests/test_native_bss_abs_index_n275.py` (15 tests OK) and the two IR test
  files `tests.test_ir_struct_call_tracking` + `tests.test_ir_struct_temp_correctness`
  (44 tests OK).

### 82.2 Not claimed

- No GCC ratio; no cross-host or kernel/Ring3 timing. The gain is a single-VM
  measurement on the fixed Linux workloads.
- The absolute-SIB form relies on the fixed low Linux image address
  (`ELF_BASE = 0x400000`, resolved `.bss` address < 2**31); it is never emitted
  for Ring3/kernel and `patch` raises rather than emitting an unrepresentable
  displacement.
- The shift-base trim applies only to `SHL` by a literal 1..127 with a bounded
  `x % 64` / `x & 63` leaf count; a stack-array bounded shift
  (`examples/algorithms/bitset-sieve.html`) pays +2 B of `.text` for the
  one-uop encoding.

## 83. N2.76 — share loop-counter registers with disjoint nested `<let>`s (2027-01-02)

Linux-only measured speedup that also shrinks `tiny-cpu` and the Linux corpus
(`compiler/native_x86.py`, `+33/−7`; PR #553, merged `bf7b0bf`, parent
`01d5032`, timing base `3d9b615`). `_nested_let_homes` runs after
`_loop_counter_homes` and treated every loop-counter register as permanently
occupied, even though a counter is live only over its own loop subtree; a
nested `<let>` whose interval is disjoint from every counter loop may now
reuse a counter register.

- Where: `_nested_let_homes(..., counter_homes=None)` records each counter's
  busy interval `[positions[loop], subtree_end[loop]]` (using the same
  pre-order statement numbering as the nested-let intervals) and its colouring
  checks a candidate interval against both the other nested lets and these
  counter intervals. A counter whose loop node cannot be located stays busy
  over the whole body. Ring3/kernel never call the pass
  (`register_locals=False`).
- `_make_frame`: loop-counter registers (and the repeat-index aliases that
  mirror them in `registers`) are no longer put into `occupied`; instead
  `counters` is passed as `counter_homes`. Top-level scalar homes,
  array-element homes, pooled constants, array views and reserved registers
  stay permanently occupied.
- The rule is general: any nested `<let>` whose interval is disjoint from
  every counter loop may reuse a counter register, so a counter of a later
  loop no longer pins a register inside an earlier hot loop.
- In `tiny-cpu` the per-step `word` scalar (`code[pc]`) lived in a stack slot
  and was reloaded on nearly every use (6–7 loads plus one store per
  interpreter step: for `word > 65535`, `op`, `a`, `b`, `imm` and
  `(word & 15) != 0`); its only counters are the two output `<for>` loops
  after the hot `<while>`. `word` now takes RBX (the register of the later
  output-loop counters, which are re-initialised at their own loops):
  `MOV RBX,[R12*8+abs32]` loads `code[pc]` straight into its home,
  `CMP RBX,0xFFFF` and `TEST BL,0xF` read it in place, and the six stack loads
  + store per step disappear.

### 83.1 Evidence (PR #553, merged `bf7b0bf`; parent `01d5032`, timing base `3d9b615`)

- Timing: same VM (4-vCPU EPYC sandbox), 5 warmups + **101 ABBA-interleaved
  paired trials**, child CPU time (`ru_utime + ru_stime`), stdout sha256
  checked against the oracle before timing (`tiny-cpu` → `9e7de317e61c…`,
  `sieve` → `c3fc390500d8…`, `fizzbuzz` → `95195a65da8d…`,
  `bytes-upper-loop` → `72cba03e8ecd…`, `wordcount` → `ea05fa9a3f08…`,
  `compute` → `3746beb60a15…`; identical for both builds, rc=0). Ratio =
  candidate / base median; paired median = median of per-pair candidate/base
  ratios; base = `origin/main` `3d9b6155`.

| workload | base median (IQR) ms | this PR median (IQR) ms | ratio | paired median |
|---|---:|---:|---:|---:|
| `tiny-cpu` (limit = 5,000,000; 20,000,016 interpreter steps) | 56.175 (55.221–57.397) | **51.702 (50.707–52.938)** | **0.9204** | **0.9197** |
| `sieve` (n = 100,000,000) | 221.064 (217.520–225.404) | 220.980 (216.573–226.288) | 0.9996 | 0.9987 |
| `fizzbuzz` (1,000,000 lines) | 5.538 (5.481–5.627) | 5.533 (5.444–5.624) | 0.9991 | 0.9987 |
| `bytes-upper-loop` (64 KiB × 64) | 3.670 (3.587–3.827) | 3.701 (3.600–3.775) | 1.0084 | 0.9950 |
| `wordcount` (22 MiB stdin) | 13.159 (12.838–13.393) | 13.189 (12.873–13.459) | 1.0023 | 0.9981 |
| `compute` control (20M xorshift) | 18.512 (18.336–18.735) | 18.510 (18.322–18.728) | 0.9999 | 0.9991 |

  **`tiny-cpu` is 1.09× faster (−8.0 %, 4.47 ms less CPU time; ratio 0.9204,
  paired 0.9197).** A second 101-pair session reproduced it: 56.176 → 51.254
  ms, ratio 0.9124, paired 0.9120. A base-vs-base self control (51 pairs,
  `tiny-cpu`) measured ratio 1.0148, paired 1.0081. `sieve`, `fizzbuzz`,
  `bytes-upper-loop`, `wordcount` and `compute` ELF binaries are
  **byte-identical** to the base build, so those rows are noise-floor controls
  only. Single-VM signal, not a certified benchmark; no GCC ratio is claimed.
- #544 harness (21 trials): peak RSS is unchanged for every workload
  (`tiny-cpu` 24 KiB, `sieve` 12,224 KiB, others 80–84 KiB). Compile time
  shows no material change: five alternating sessions of 30 compiles of
  `tiny-cpu` gave base medians 12.3–12.9 ms and candidate medians 12.5–13.4 ms
  (minimum 12.08 vs 12.06 ms); the single harness reading (13.4 → 15.2 ms) is
  noise.
- Size: `tiny-cpu` `.text` 1,607 → **1,593 B** (−14), `.data` 400 B
  unchanged; `sieve` 1,243/139, `fizzbuzz` 436/251, `bytes-upper-loop` 404/16,
  `wordcount` 742/319 and `compute` control 292/8 are identical binaries. 14
  `examples/algorithms/` programs `.text` 9,394 → **9,356 B** (−38), `.data`
  4,294 B unchanged; 14 `benchmarks/compute/` programs `.text` 4,814 B /
  `.data` 131 B (all 14 sha256 identical); whole 64-program Linux
  `examples/**` corpus `.text` 35,747 → **35,709 B** (−38), `.data` 9,432 B.
  Only three of the 64 compiling corpus programs change:
  `examples/algorithms/memory-pool.html` 729 → 695 B (−34),
  `examples/algorithms/rule30.html` 909 → 905 B (−4) and
  `examples/algorithms/sort-search.html` 502 → 502 B (same size, register
  assignment changed); the other 61 are byte-identical. Ring3 + kernel
  images/errors over `examples/**` (including `libraries-app.html`):
  **164/164 identical** (user: 35 compiled sha256 hashes + 47 identical
  errors; kernel: 23 compiled sha256 hashes + 59 identical errors; 0 diffs).
- Correctness: new `tests/test_native_counter_register_reuse_n276.py` —
  **11 tests**: allocation pins (a disjoint later counter is shared in RBX; a
  nested let inside the counter loop is not shared; a nested let live across
  the counter loop is not shared; a nested let dead before a later counter
  loop is shared; an unlocatable counter stays conservative over the whole
  body); `tiny-cpu` `word` → RBX with a slots-free frame and encoding markers
  `MOV RBX,[R12*8+abs32]` / `TEST BL,0xF`; Ring3 and kernel compile without
  calling `_nested_let_homes` (mock refuses); C ↔ native parity for a
  shared-counter program, an overlapping nested-let program, a call-free
  function with sequential loops, and `benchmarks/linux/tiny-cpu.html`
  against `scripts.benchmark_linux.tiny_cpu_reference` at limits 1, 9 and
  200.
- PR local: `python3 -m pytest tests/test_native*.py` — **1,034 passed,
  7 skipped, 2,185 subtests passed**; `python3 -m unittest discover -s tests
  -p 'test_native*.py'` — **1,041 tests OK (skipped=7)**;
  `python3 scripts/test_native_linux.py` — ALL NATIVE PROOFS PASS (48 PASS
  lines); `scripts/test_native_fuzz.py --cases 1000` on fresh seeds
  `20270110`, `20270111`, `20270112` — PASS (1000 compared each, 0 refused,
  215/215/210 runtime-fault agreements, 0 mismatch);
  `tests.test_benchmark_linux tests.test_benchmark_compute` 31 tests OK
  (skipped=4); `.agents/check_standards.py .` PASS; `scripts/check_docs.py`
  OK.
- PR #553 CI (head `1ef1983`, merge `bf7b0bf`): all required checks pass
  (`test`, Full compiler/kernel/site validation, CodeQL, Agent standards
  integrity, Change scope, Dependency review, Gitleaks; docs/site lanes
  skipped; Sourcery review success; cubic neutral).
- This docs sync re-measured on `92c9a34` (with gcc on PATH): `tiny-cpu`
  `.text` 1,593 B / `.data` 400 B; `sieve` 1,243/139; `fizzbuzz` 436/251;
  `bytes-upper-loop` 404/16; `wordcount` 742/319; `compute` control 292/8;
  64-program Linux `examples/**` corpus 35,709 B / 9,432 B (64 compiled,
  18 identical errors); 14 algorithm programs 9,356 B / 4,294 B; 14 compute
  kernels 4,814 B / 131 B; Ring3/kernel 164/164 hashes identical to base
  parent `01d5032`; and re-ran
  `tests/test_native_counter_register_reuse_n276.py` (11 tests OK).

### 83.2 Not claimed

- No GCC ratio; no cross-host or kernel/Ring3 timing. The gain is a single-VM
  measurement on the fixed Linux workloads.
- The register sharing only applies where `register_locals` is on (Linux) and
  only reuses a counter register whose loop-subtree interval is disjoint from
  the nested let's interval; Ring3/kernel images are byte-identical.

## 84. N2.77 — prune range-decided unsigned branches (2027-01-02)

Linux-only measured speedup that also shrinks `tiny-cpu` and the Linux corpus
(`compiler/native_x86.py`, `+114/−0`; PR #560, merged `87a7740`, timing base
`bf7b0bff`). `_proven_array_bounds` already carried exact unsigned intervals
from literal array contents, taken guard clauses, `<for>` ranges and loop
invariants, but only used them to tag array accesses; the pass now decides a
conditional test outright from those intervals and prunes it in place.

- Where: `_test_truth(test, facts)` answers only for unsigned comparisons whose
  operands both have total, fault-free intervals (plus `not` and
  short-circuit `and`/`or` in source order). Signed tests, unproven array
  loads and calls stay open; an unknown operand before a constant-deciding
  operand keeps the whole test open, so its runtime fault is preserved (an
  out-of-bounds `a[i] == 0 and 1 == 0` still exits 66 with
  `HTMLK_ARRAY_BOUNDS`).
- The two pruning paths in `_proven_array_bounds.rewrite`: a test the
  intervals settle **false** keeps only its fallthrough and its negated facts
  (`alt_start = merge(current, _negated_test_facts(test))`); the dead body
  (including any `break`/`return`/halt) is not emitted. A test settled
  **true** flattens its body into the enclosing block with the test's range
  facts and drops the unreachable alternative.
- The rule is general, not benchmark-specific: six example programs shrink
  and none grow. Linux-only (inside the existing `_optimize_operands` gate);
  `compile_user_source` / `compile_kernel_source` never enter the optimizer.
- In `tiny-cpu` the literal `code` array's value hull tops out at 25,092, so
  the `word > 65535` guard is provably false and disappears. Its
  `op = word >> 12` range is then `0..6`, which removes `op > 7`, the
  unreachable final `op == 7` switch case, and (through the switch chain's
  else facts) the last `op == 6` test before its case body. All remaining
  validation guards stay.

### 84.1 Evidence (PR #560, merged `87a7740`; timing base `bf7b0bff`)

- Timing: same VM (4-vCPU AMD EPYC 9R45, Linux 6.12.123), 5 warmups +
  **101 ABBA-interleaved paired trials**, child CPU time (`ru_utime +
  ru_stime` via `wait4`), stdout sha256 checked against the oracle before
  timing (`tiny-cpu` → `9e7de317e61c…`, `sieve` → `c3fc390500d8…`,
  `fizzbuzz` → `95195a65da8d…`, `bytes-upper-loop` → `72cba03e8ecd…`,
  `wordcount` → `ea05fa9a3f08…`, `compute` → `3746beb60a15…`; identical for
  both builds, rc=0). Ratio = candidate / base median; paired median =
  median of per-pair candidate/base ratios; base = `main` `bf7b0bff`.

| workload | base median (IQR) ms | this PR median (IQR) ms | ratio | paired median |
|---|---:|---:|---:|---:|
| `tiny-cpu` (limit = 5,000,000; 20,000,006 interpreter steps) | 50.062 (49.411–50.787) | **39.071 (38.338–39.783)** | **0.7805** | **0.7785** |
| `sieve` (n = 100,000,000) | 213.076 (209.613–216.307) | 211.651 (208.483–215.454) | 0.9933 | 0.9927 |
| `fizzbuzz` (1,000,000 lines) | 5.156 (5.127–5.198) | 5.145 (5.115–5.190) | 0.9979 | 0.9967 |
| `bytes-upper-loop` (64 KiB × 64) | 3.393 (3.335–3.485) | 3.355 (3.302–3.457) | 0.9888 | 0.9916 |
| `wordcount` (22 MiB stdin) | 12.285 (12.118–12.534) | 12.266 (12.071–12.538) | 0.9985 | 1.0024 |
| `compute` control (20M xorshift) | 18.185 (18.101–18.285) | 18.161 (18.091–18.261) | 0.9987 | 0.9990 |

  **`tiny-cpu` is 21.9 % faster (ratio 0.7805, paired 0.7785; ≈11.0 ms less
  CPU time).** A second independent 101-pair session reproduced it: 50.519 →
  39.262 ms, ratio 0.7772, paired 0.7743. A base-vs-base self control (51
  pairs, `tiny-cpu`) measured ratio 0.9967, paired 0.9953. `sieve`,
  `fizzbuzz`, `bytes-upper-loop`, `wordcount` and `compute` ELF binaries are
  **byte-identical** to the base build, so those rows are noise-floor controls
  only. Single-VM signal, not a certified benchmark; no GCC ratio is claimed.
- #544 harness (`scripts/benchmark_linux.py --htmlk-only --workloads tiny-cpu
  --trials 21 --warmups 3`, limit 5,000,000): child peak RSS is unchanged at
  **24 KiB median** (base samples 24/28/24, candidate 20/24/24). Single-reading
  compile 13.889 → 13.303 ms, build 14.045 → 13.452 ms, artifact 2,384 →
  2,304 B. Five alternating sessions of 30 compiles each gave base medians
  12.04–12.18 ms (min 11.74–11.96) and candidate medians 11.46–11.89 ms
  (min 11.24–11.59): compile time is no worse (slightly lower because the
  rewritten IR is smaller).
- Size: `tiny-cpu` `.text` 1,593 → **1,516 B** (−77), `.data` 400 B
  unchanged; the other five Linux workloads are byte-identical ELF. 14
  `examples/algorithms/` programs `.text` 9,356 → **9,281 B** (−75), `.data`
  4,294 B unchanged; whole 64-program Linux `examples/**` corpus `.text`
  35,709 → **35,497 B** (−212), `.data` 9,432 → **9,397 B** (−35). Six
  changed Linux examples (all smaller):
  `examples/algorithms/tiny-cpu.html` 848 → 773 B,
  `examples/block-locals.html` 411 → 385 B,
  `examples/else-kernel.html` 466 → 437 B (`.data` 78 → 58 B),
  `examples/elseif-kernel.html` 439 → 385 B (`.data` 54 → 39 B),
  `examples/ergonomic-program.html` 286 → 272 B and
  `examples/starters/total.html` 286 → 272 B; the other 58 compiled Linux
  programs and all 17 refused entries are identical. Ring3 + kernel
  images/errors over `examples/**`: **164/164 identical** (Linux-only pass;
  `compile_user_source` / `compile_kernel_source` never enter the optimizer).
- Correctness: new `tests/test_native_range_branch_pruning_n277.py` —
  **10 tests**: literal-array hull guard pruning, true-branch flattening with
  dropped else, guard-narrowed follow-up guard, open array-load and signed
  comparisons left untouched, `_test_truth` totality/short-circuit checks,
  C ↔ native parity on pruned/flattened programs, fault-order preservation
  for `and`/`or`, `tiny-cpu` guard removal plus oracle output, and Ring3/kernel
  never calling the pass. `tests/test_native_backend.py` and
  `tests/test_native_perf_n2.py`: six existing tests that isolate earlier
  passes or pin branch encodings now also patch `_test_truth` closed, matching
  how they already patch `_prune_constant_branches` /
  `_reuse_scalar_expressions`.
- PR local: `python3 -m pytest tests/test_native*.py` — **1,044 passed,
  7 skipped, 2,185 subtests passed**; `python3 scripts/test_native_linux.py` —
  **ALL NATIVE PROOFS PASS**; fresh fuzz seeds `20270121`, `20270122`,
  `20270123` × 1,000 cases — **0 mismatch, 0 refused** (213 / 215 / 234
  runtime faults agreed by both backends; every compared program matched the
  C backend); `.agents/check_standards.py .` PASS; `scripts/check_docs.py`
  OK; `scripts/roadmap.py --check` valid; `scripts/agent_feature_map.py
  validate` verified 48 features.
- Cumulative with N2.76 (same VM, separate sessions — keep the session bases
  distinct, do not chain the ratios): N2.76 (`3d9b6155` → `bf7b0bf`)
  56.175 → 51.702 ms, then N2.77 (`bf7b0bff` → `87a7740`) 50.062 → 39.071 ms;
  end-to-end `tiny-cpu` 56.175 → 39.071 ms is ≈0.70× (~30 % less child CPU
  time) across the two merges. The two sessions read the same N2.76 state as
  51.702 ms vs 50.062 ms; the gap is session-to-session variance.

### 84.2 Not claimed

- No GCC ratio; no cross-host, kernel or Ring3 timing. The gain is measured
  on one VM on the fixed Linux workloads; only `tiny-cpu` changes binary
  among them.
- Branch pruning does not attempt to prove loops infinite or rewrite `<while>`
  tests themselves; it only removes an `if` test that the carried unsigned
  intervals already settle, and leaves open, signed or potentially faulting
  tests unchanged.
- QEMU Ring3 / kernel boot gates were not run in the PR #560 sandbox (no QEMU
  available); byte-identical target hashes cover the codegen boundary.

## 85. N2.78 — destination-form nested leaf chains and indexed frame word read-modify-write (2027-01-02)

Linux-only measured speedup that also shrinks `tiny-cpu`, three algorithm
programs and three compute kernels (`compiler/native_x86.py`, `+102/−18`;
PR #572, merged 2027-01-02 04:01 KST / 2027-01-01 19:01 UTC at `9ecb9d3`;
timing base `74105c8e`). Two general hot-path trims, both behind the existing
`_optimize_operands` gate so Ring3 and kernel images are byte-identical
(164/164 example hashes).

- Where (nested leaf-binary chain): `_emit_leaf_binary` — N2.19's destination
  form `dst = left op right`, which covered only single non-faulting loads —
  now also accepts a nested `BinaryIR` left operand (`a = (word >> 8) & 15`)
  and computes it through the new `_emit_destination_left`, which recurses
  into `_emit_leaf_binary` (already atomic: it emits only when the whole chain
  is accepted). Result: `MOV dst, leaf` followed by one in-place operation per
  level. A zero-result form (overshift `count >= width`, multiply by zero)
  still requires a leaf left operand, because a nested tree may contain a
  division whose fault must keep happening; when the destination already
  holds the right operand, a nested left tree is refused (the general path
  keeps it, since writing the left into `dst` first would destroy the right
  value).
- Where (indexed frame word RMW): `_emit_indexed_element_update` — N2.38's
  in-place element update, which matched only a literal operand
  (`a[i] = a[i] op k`) — now also accepts any call-free non-literal value
  (`regs[a] = regs[a] + regs[b]`) through the new
  `_Assembler.mem_alu_rr_indexed` (`ADD/SUB/AND/OR/XOR [rbp + index*8 + disp],
  reg`) when the index is a stable register home (`frame.homes()`), removing
  the duplicate load of the destination and its store back. The index's
  bounds guard is emitted **before** the value is evaluated, so an
  out-of-range index still exits 66 before a division inside the value exits
  65; one guard covers both the store and its matching load, emitted whenever
  either access is not already proven in range. A subtraction keeps the load on
  the left (`vals[i] -
  regs[i]` keeps the general path); a calling value or a non-variable /
  non-home index keeps the general path; only u64/i64 word arrays qualify.
- Effect in `tiny-cpu`: `a = (word >> 8) & 15` becomes `MOV R15, RBX; SHR R15,
  8; AND R15, 15` (4 → 3 instructions); `regs[a] += regs[b]` / `-=` becomes
  `MOV RCX,[b]; MOV RCX,[rbp+RCX*8+disp]; ADD/SUB [rbp+R15*8+disp], RCX`
  (5 → 3 instructions); the interpreter loop's ADD step drops from 46 to 43
  instructions and the SUB step from 48 to 45 (JNZ 51 → 50), with two frame
  memory operations removed from every add/sub step. In the `local-cse`
  compute kernel, `v = a + b + 1` becomes `MOV R8, R10; ADD R8, R11; INC R8`
  (45 → 42 B).
- The rule is general, not benchmark-specific: three of the 64 compiling Linux
  corpus programs change and all shrink. Linux-only (inside the existing
  `_optimize_operands` gate); `compile_user_source` / `compile_kernel_source`
  never enter the optimizer.

### 85.1 Evidence (PR #572, merged `9ecb9d3`; timing base `74105c8e`)

- Timing: same VM (4-vCPU AMD EPYC 9R45, Linux 6.12.123), 5 warmups +
  **101 ABBA-interleaved paired trials**, child CPU time (`ru_utime +
  ru_stime` via `wait4`), stdout sha256 checked against the oracle before
  timing (`tiny-cpu` → `9e7de317e61c…`, `sieve` → `c3fc390500d8…`,
  `fizzbuzz` → `95195a65da8d…`, `bytes-upper-loop` → `72cba03e8ecd…`,
  `wordcount` → `ea05fa9a3f08…`, `compute` → `3746beb60a15…`; identical for
  both builds, rc=0). Ratio = candidate / base median; paired median =
  median of per-pair candidate/base ratios; base = `main` `74105c8e`.

| workload | base median (IQR) ms | this PR median (IQR) ms | ratio | paired median |
|---|---:|---:|---:|---:|
| `tiny-cpu` (limit = 5,000,000; 20,000,006 interpreter steps) | 43.682 (42.379–44.925) | **38.876 (38.096–40.047)** | **0.8900** | **0.8925** |
| `sieve` (n = 100,000,000) | 233.629 (230.548–238.000) | 234.678 (230.149–239.825) | 1.0045 | 1.0039 |
| `fizzbuzz` (1,000,000 lines) | 5.725 (5.662–5.784) | 5.715 (5.643–5.814) | 0.9983 | 0.9996 |
| `bytes-upper-loop` (64 KiB × 64) | 3.743 (3.664–3.896) | 3.747 (3.654–3.828) | 1.0011 | 1.0013 |
| `wordcount` (22 MiB stdin) | 13.381 (13.153–13.608) | 13.365 (13.187–13.794) | 0.9988 | 1.0047 |
| `compute` control (20M xorshift) | 20.545 (20.188–20.881) | 20.576 (20.316–20.852) | 1.0015 | 1.0002 |

  **`tiny-cpu` is 11.0 % faster (ratio 0.8900, paired 0.8925; ≈4.8 ms less
  CPU time).** A second independent 101-pair session reproduced it: 41.879 →
  37.317 ms, ratio 0.8911, paired 0.8948. A base-vs-base self control (51
  pairs, `tiny-cpu`) measured ratio 0.9852, paired 0.9929. `sieve`,
  `fizzbuzz`, `bytes-upper-loop`, `wordcount` and `compute` ELF binaries are
  **byte-identical** to the base build, so those rows are noise-floor controls
  only. Single-VM signal, not a certified benchmark; no GCC ratio is claimed.
- Layout sensitivity check (supplementary, diagnostic only — not part of the
  patch): shifting the whole code image by 0–15 NOP bytes at entry and
  re-running 15 ABBA pairs against the same base, the N2.78 binary was faster
  in 14 of 16 placements, median ratio 0.9328 (range 0.8899–1.0755). The
  tight interpreter loop is strongly alignment-sensitive on this host; the
  instruction and memory-operation reductions are the stable effect, the
  exact per-build percentage is not.
- #544 harness (`scripts/benchmark_linux.py --htmlk-only --workloads tiny-cpu
  --trials 21 --warmups 3`, limit 5,000,000): child peak RSS is unchanged at
  **24 KiB median** (base samples 20/24/24, candidate 24/24/28); artifact
  2,304 → 2,288 B. Single-reading compile 16.41 → 16.65 ms, build 16.64 →
  16.89 ms. Five alternating sessions of 30 compiles each gave base medians
  12.76–14.04 ms and candidate medians 12.60–13.48 ms: compile time is no
  worse.
- Size: `tiny-cpu` `.text` 1,516 → **1,497 B** (−19), `.data` 400 B
  unchanged; the other five Linux workloads are byte-identical ELF. 14
  `examples/algorithms/` programs `.text` 9,281 → **9,250 B** (−31), `.data`
  4,294 B unchanged; whole 64-program Linux `examples/**` corpus `.text`
  35,497 → **35,466 B** (−31), `.data` 9,397 B unchanged; 14 compiled compute
  kernels `.text` 4,814 → **4,799 B** (−15), `.data` 131 B unchanged. Three
  changed Linux examples (all smaller):
  `examples/algorithms/tiny-cpu.html` 773 → 751 B,
  `examples/algorithms/rule30.html` 905 → 899 B,
  `examples/algorithms/min-heap.html` 581 → 578 B; the other 61 compiled
  Linux programs and all 17 refused entries are identical. Compute kernels
  that change (all smaller): `calls` 318 → 312 B, `noninline` 318 → 312 B,
  `local-cse` 302 → 299 B; the other 11 are identical. Ring3 + kernel
  images/errors over `examples/**`: **164/164 identical** (Linux-only;
  `compile_user_source` / `compile_kernel_source` never enter the optimizer).
- Correctness: new `tests/test_native_frame_rmw_destination_tree_n278.py` —
  **20 tests**: encoder vectors and RSP rejection, indexed RMW for
  ADD/SUB/XOR/OR/AND and i64, commutative load-on-right, subtraction with
  load on right kept general, calling value and non-variable index kept
  general, destination load absent, read-old-once semantics, bounds fault 66
  before value division fault 65, Ring3/kernel gates (non-vacuous), nested
  destination tree bytes for `tiny-cpu` and the `local-cse` kernel size,
  C ↔ native parity on tree arithmetic, the overshift / multiply-by-zero
  fault regression, and `tiny-cpu` oracle output for limits 1/9/200.
  `tests/test_native_nested_let_homes.py`: pins the `local-cse` kernel
  function size, which this change shrinks from 45 to 42 B (expected value
  updated with a comment). Fuzz seed `20270132` (case 16) caught the
  first-draft hole (`(v % (v - v)) >> 11400714819323198485` had dropped the
  divide-by-zero exit 65); the fix keeps the general path for a nested left
  there, with a regression test pinning it.
- PR local: `python3 -m pytest tests/test_native*.py -q` — **1,073 passed,
  1 skipped, 2,328 subtests passed**; `python3 scripts/test_native_linux.py` —
  **ALL NATIVE PROOFS PASS** (48 PASS lines); fresh fuzz seeds `20270131`,
  `20270132`, `20270133` × 1,000 cases — **0 mismatch, 0 refused** (every
  compared program matched the C backend); `.agents/check_standards.py .`
  PASS; `scripts/check_docs.py` OK; `scripts/roadmap.py --check` valid;
  `scripts/agent_feature_map.py validate` verified 48 features. PR #572 CI
  checks pass (Full validation, CodeQL, Agent standards, Change scope,
  Dependency review, Gitleaks, test).
- Baseline: the #572 timing base `74105c8e` already includes N2.77 (`87a7740`
  is an ancestor), so the 0.8900 ratio is incremental on top of N2.77; no
  chained cumulative claim is made here.

### 85.2 Not claimed

- No GCC ratio; no cross-host, kernel or Ring3 timing. The gain is measured
  on one VM on the fixed Linux workloads; only `tiny-cpu` changes binary
  among them. The tight interpreter loop is alignment-sensitive on this host,
  so the exact per-build percentage is not a stable quantity; the instruction
  and memory-operation reductions are.
- The nested destination form only applies to 64-bit canonical operations on
  non-faulting leaf chains (and u32 forms `_emit_leaf_binary` already
  accepted); the indexed frame RMW requires a register-homed variable index
  and a call-free value operand.
- QEMU Ring3 / kernel boot gates were not run in the PR #572 sandbox (no QEMU
  available); byte-identical target hashes cover the codegen boundary, and CI
  full-validation runs the QEMU stages.

## 86. N2.79 — loop-versioned array bounds guards for bounded leaf loops (2027-01-02)

Linux-only measured speedup that grows only `sieve` by 119 B of `.text`
(`compiler/native_x86.py`, `+253/−0`; new
`tests/test_native_loop_bound_versioning_n279.py`, 14 tests; PR #582, merged
2027-01-02 05:09 KST / 2027-01-01 20:09 UTC at `efdcd00`; timing base `9bb1ed25`,
which already includes N2.78 `9ecb9d3`). Inside the existing `_optimize_operands`
gate so Ring3 and kernel images are byte-identical (164/164 example hashes).

- Where: `_version_bounded_loops`, a pre-pass called at entry to
  `_proven_array_bounds`, wraps a qualifying bounded leaf loop in one entry
  guard and emits a fast copy plus the original slow copy:

  ```
  if bound < D * length:   # D * length + 1 for an exclusive test
      fast loop            # the access proof drops the per-iteration guard
  else:
      slow loop            # unchanged: same fault at the same iteration
  ```

- Qualifying loop (`_versioned_loop_candidate`, `_leaf_loop_body`,
  `_loop_test_upper_bound`, `_loop_bound_index_scale`,
  `_guarded_accesses_before_write`): a leaf body holding only `<set>`,
  `<store>`, `<if>`, `<break>` and `<continue>` (no nested loop, declaration
  or call); an unsigned test `v <= B` or `v < B` with both sides the test's
  unsigned operand type; `v` written by the loop and the stable variable `B`
  never written by it (including no array store through `B`); and a
  runtime-checked array access inside the body that indexes with `v`, `v / D`
  or `v >> s` (D = 1 for `v`) and appears textually before the first write to
  `v`.
- Guard threshold: `D * length` for `<=`, `D * length + 1` for `<`, kept
  inside the proof domain (`< 2**31`) and the operand type's range. The
  candidate is accepted only when `_test_range_facts` (with the guard narrowing
  `B` to `0..threshold-1`) plus `_index_range` predict that the guard and loop
  test prove the access (`(D * length - 1) / D = length - 1`), so no
  speculative copy is emitted.
- Fast copy: `_clone_ir_tree` deep-copies the loop with fresh node identities
  (bindings are shared because a leaf body declares none). The existing
  `_proven_array_bounds` rewrite proves the fast copy's accesses from the
  guard-narrowed bound; on the fast copy only, the loop head merges
  `_head_test_facts` so a written variable without an entry interval
  (`m = p * p`) still gets its test cap. All non-versioned loops keep their
  original nodes and identities.
- Slow copy: the original loop under the negated guard. Nothing is removed
  from it, so an input at or past the boundary still faults with the same exit
  status at the same iteration.
- Effect in `sieve`: both inner loops version (`limit < 100000064`, i.e.
  `1562501 * 64`). The marking loop becomes `MOV R10, RBX; SHR R10, 6; MOV
  EAX, 1; MOV RCX, RBX; SHL RAX, CL; OR [R10*8+abs32], RAX; ADD RBX, R12; CMP
  RBX, R13; JBE` (11 → 9 instructions) and the counting loop drops its
  `CMP/JAE` guard (15 → 13 instructions). Only `sieve` in the Linux corpus
  changes; `bitset-sieve` and `crc32` flatten their literal-bound guard to
  the fast copy and keep identical binaries.
- Known follow-ups (code duplication only; no soundness break is reachable
  because HTMLK has no mutable globals, so a call cannot change the stable
  bound `B` or the loop variable `v` the fast-copy proof relies on):
  `_leaf_loop_body` tests statement types only, so a `CallIR` nested in a
  `<set>` / `<store>` / `<if>` expression still passes the leaf filter and is
  cloned into both copies; and an access after an unconditional
  `<break/>` / `<continue/>` (unreachable code) still triggers versioning.
  Hardening follow-up: apply `_call_free_expr` to `SetIR.value`,
  `StoreIR.index/value` and `IfIR.test` in `_leaf_loop_body`, and stop
  `_guarded_accesses_before_write` at an unconditional break or continue.

### 86.1 Evidence (PR #582, merged `efdcd00`; timing base `9bb1ed25`)

- Timing: same VM (4-vCPU AMD EPYC 9R45, Linux 6.12.123), 5 warmups +
  **101 ABBA-interleaved paired trials**, child CPU time (`ru_utime +
  ru_stime` via `wait4`), stdout sha256 checked against the oracle before
  timing (`tiny-cpu` → `9e7de317e61c…`, `sieve` → `c3fc390500d8…`,
  `fizzbuzz` → `95195a65da8d…`, `bytes-upper-loop` → `72cba03e8ecd…`,
  `wordcount` → `ea05fa9a3f08…`, `compute` → `3746beb60a15…`; identical for
  both builds, rc=0). Ratio = candidate / base median; paired median =
  median of per-pair candidate/base ratios; base = `main` `9bb1ed25`.

| workload | base median (IQR) ms | this PR median (IQR) ms | ratio | paired median |
|---|---:|---:|---:|---:|
| `sieve` (n = 100,000,000) | 243.783 (240.270–248.398) | **216.752 (213.682–221.283)** | **0.8891** | **0.8891** |
| `tiny-cpu` (byte-identical) | 40.144 (39.327–41.362) | 40.775 (39.228–41.852) | 1.0157 | 1.0147 |
| `fizzbuzz` (byte-identical) | 6.106 (6.003–6.187) | 6.073 (6.006–6.164) | 0.9946 | 0.9975 |
| `bytes-upper-loop` (byte-identical) | 3.959 (3.866–4.098) | 4.012 (3.881–4.176) | 1.0134 | 1.0088 |
| `wordcount` (byte-identical) | 14.070 (13.839–14.447) | 14.060 (13.775–14.334) | 0.9993 | 0.9960 |
| `compute` control (byte-identical) | 21.565 (21.292–22.137) | 21.524 (21.247–21.922) | 0.9981 | 0.9958 |

  **`sieve` is 11.1 % faster (ratio 0.8891, paired 0.8891; ≈27.0 ms less CPU
  time).** A second independent 101-pair session reproduced it: 244.868
  (240.875–250.140) → 216.752 (213.277–221.828) ms, ratio 0.8852, paired
  0.8832. A base-vs-base self control (51 pairs) measured ratio 1.0052, paired
  0.9998. `tiny-cpu`, `fizzbuzz`, `bytes-upper-loop`, `wordcount` and
  `compute` ELF binaries are **byte-identical** to the base build, so those
  rows are noise-floor controls only. Single-VM signal, not a certified
  benchmark; no GCC ratio is claimed.
- Layout sensitivity check (supplementary, diagnostic only — not part of the
  patch): shifting the candidate code image by 0–15 NOP bytes at entry and
  running 15 ABBA pairs against the same base, the N2.79 binary was faster in
  **16 of 16 placements**, median ratio **0.8873** (range 0.8700–0.9138).
- #544 harness (`scripts/benchmark_linux.py --htmlk-only --workloads sieve
  --trials 21 --warmups 3`, n = 100,000,000): child peak RSS median is
  identical at **12,228 KiB** (base samples 12224/12228/12228, candidate
  12220/12232/12228); child CPU median 244.418 → **215.462 ms**, wall median
  245.538 → **215.486 ms**; artifact 1,771 → 1,891 B, `.text` 1,243 →
  1,362 B. Single-reading compile / build 8.459 / 8.659 → 9.895 / 10.079 ms.
  Five alternating sessions of 30 compiles each on `sieve.html` gave base
  medians 7.086–7.613 ms (min 6.736–7.022) and candidate medians 8.487–8.913
  ms (min 8.009–8.344): **compile time is ~1.2 ms higher for `sieve`**
  because the two inner loops are duplicated through the remaining passes and
  codegen. On `tiny-cpu.html` (five alternating sessions of 50 compiles each)
  base medians 13.292–13.765 ms and candidate 13.461–14.104 ms (within
  ~1–3 %); the `tiny-cpu` harness row is unchanged (RSS 24 → 20 KiB, compile
  16.422 → 16.174 ms, artifact 2,288 B, `.text` 1,497 B).
- Size: `sieve` `.text` 1,243 → **1,362 B** (+119), `.data` 139 B unchanged;
  the other five Linux workloads are byte-identical ELF. 14
  `examples/algorithms/` programs `.text` 9,250 B / `.data` 4,294 B unchanged;
  whole 64-program Linux `examples/**` corpus `.text` 35,466 B / `.data`
  9,397 B unchanged; 14 compiled compute kernels `.text` 4,799 B / `.data`
  131 B unchanged. Only `benchmarks/linux/sieve.html` changes; it grows by one
  duplicated loop body per versioned inner loop plus two short entry guards
  (+119 B `.text`, +120 B artifact 1,771 → 1,891 B). Every other Linux corpus
  program, compute kernel and Ring3/kernel entry is identical; all 17 refused
  Linux entries are unchanged. Ring3 + kernel images/errors over
  `examples/**`: **164/164 identical** (Linux-only; `compile_user_source` /
  `compile_kernel_source` never enter the optimizer).
- Correctness: new `tests/test_native_loop_bound_versioning_n279.py` —
  **14 tests**: guard threshold for inclusive and exclusive tests,
  division/shift/direct index scales, literal-bound flattening, negative
  shapes (rewritten bound, access after write, signed test, reversed
  comparison, declaration or nested loop in the body, compound index,
  threshold at the proof limit), Ring3/kernel never entering the pass,
  `sieve` versioning (2 guards, 3 unguarded accesses), native ↔ C parity and
  exact boundary faults for inclusive/exclusive/division/shift/u32 loops,
  and `sieve` known outputs. `tests/test_native_bss_abs_index_n275.py` and
  `tests/test_native_nested_index_bounds.py` isolate the pre-pass in their
  spy-count and `proven()` helpers so those assertions read the unversioned
  rewrite.
- PR local: `pytest tests/test_native*.py -q` — **1,086 passed, 7 skipped,
  2,285 subtests passed**; `python3 scripts/test_native_linux.py` — **ALL
  NATIVE PROOFS PASS** (48 PASS lines); fresh fuzz seeds `20270201`,
  `20270202`, `20270203` × 1,000 cases — **0 mismatch, 0 refused** (225 / 231
  / 226 runtime faults agreed by both backends); targeted boundary
  differential check of the new pass (189 loop programs covering lengths 1–5,
  scales 1/2/4/64, `<=` and `<`, two starts, three strides, inputs at
  `threshold − 2 … threshold + step`): **1,385 native ↔ C runs, 0
  mismatches** (exit status, stdout, stderr compared); `pytest
  tests/test_benchmark_linux.py tests/test_benchmark_compute.py -q` — 27
  passed, 4 skipped, 63 subtests passed; `.agents/check_standards.py .` PASS;
  `scripts/check_docs.py` OK; `scripts/roadmap.py --check` valid.
- PR #582 CI on head `422f0835`: 17 checks — 13 success, 3 skipped, 1
  neutral, 0 failed; `Full compiler, kernel, and site validation` run
  `53190795017` (job `164715490933`) success (11m 43s), CodeQL, Gitleaks,
  Agent standards integrity, `test`, Dependency review and Sourcery review
  success; skipped by the path filter: `Markdown-only documentation
  validation`, `Static site validation`, `Homepage ownership metadata
  validation`; cubic neutral.
- Baseline: the #582 timing base `9bb1ed25` already includes N2.78
  (`9ecb9d3` is an ancestor) and the intervening merges are boot (`#579`) and
  docs/hint only, so the 0.8891 ratio is incremental on top of N2.78; no
  chained cumulative claim is made here.

### 86.2 Not claimed

- No GCC ratio; no cross-host, kernel or Ring3 timing. The gain is measured
  on one VM on one host; only `sieve` changes binary among the six Linux
  workloads.
- QEMU Ring3 / kernel boot gates were not run in the PR #582 sandbox (no QEMU
  available); byte-identical target hashes cover the codegen boundary, and CI
  full-validation runs the QEMU stages.
- Versioning only covers the listed shapes (unsigned variable-on-left test,
  variable bound, leaf loop, `v` / `v / D` / `v >> s` index before any write
  to `v`); other bounds guards keep their previous code. The extra `.text`
  (+119 B on `sieve`) and compile time (~+1.2 ms on `sieve`) on versioned
  loops are the explicit cost of the change.
- The nested-call and unreachable-code-after-`<break/>`/`<continue/>`
  versioning noted above is code duplication only (no mutable globals); it is
  left as a hardening follow-up.

## 87. N2.80 — `read_word` fast-path scanner for Linux word reads (2027-01-02)

Linux-only measured speedup that grows only `benchmarks/linux/wordcount.html`
by 45 B of `.text` (`compiler/native_x86.py`, `+32/−1`; new
`tests/test_native_read_word_fast_n280.py`, 18 tests / 19 subtests; PR #594,
merged 2027-01-02 06:18 KST / 2027-01-01 21:18 UTC at `c83f31c`; timing base
`main` `f243f3fa`, which already includes N2.79 `efdcd00`). Inside the existing
`_optimize_operands` gate so Ring3 and kernel images are byte-identical
(164/164 example hashes).

- Where: the Linux `<read mode="word">` helper (`read_word`). N2.71 put the
  stdin cursor (`RSI`), buffer end (`RDX`), buffer (`RDI`) and cap (`RCX`) in
  registers and classified each byte with the 256-entry table, but the content
  loop still checked the buffer end on every byte (10 instructions per content
  byte, 3 conditional branches):

  ```
  word_loop:  cmp r8, rcx ; jae out_of_range
              mov [rdi+r8], al ; inc r8
              cmp rsi, rdx ; jae refill_word      <- dropped on the fast path
              movzx eax, [rsi] ; inc rsi
              cmp byte [r11+rax], 0 ; jne word_loop
  ```

- Gate: a refill happens only once per 64 KiB. At the first content byte
  (after the whitespace skip, or after a `refill_skip`), a 4-instruction gate
  compares the remaining buffered bytes against cap:

  ```
  mov r9, rdx ; sub r9, rsi ; sub r9, rcx ; jbe word_loop    ; slow when avail <= cap
  ```

  Unsigned `avail = RDX - RSI > cap` (`avail - cap` leaves CF=0 and ZF=0)
  means every byte the cap check accepts still has a following byte inside the
  buffer (`RSI <= RDX` holds on every path into the gate, including after a
  `stdin_getc` refill). The gate never forms `cap + 1`, so a huge cap cannot
  overflow into the fast path.
- Fast loop: drops the per-byte refill check and runs **8 instructions per
  content byte** (cap check, store, advance, fetch, classify, branch):

  ```
  fast_word_loop: cmp r8, rcx ; jae out_of_range
                  mov [rdi+r8], al ; inc r8
                  movzx eax, [rsi] ; inc rsi
                  cmp byte [r11+rax], 0 ; jne fast_word_loop
                  jmp finish
  ```

- Slow path: `avail == cap` and `avail < cap` (near a 64 KiB refill, small
  buffers, boundary cases) fall back to the original N2.71 loop, kept verbatim
  with its `refill_word` stub. `R9` is used as a scratch only after the last
  `stdin_getc` call; the fault point, the consumed terminator, cursor hand-off
  and exit codes are unchanged.
- Disassembly of the new path (`wordcount`): gate
  `49 89 d1 49 29 f1 49 29 c9 76`, fast loop
  `49 39 c8 0f 83 … 42 88 04 07 49 ff c0 0f b6 06 48 ff c6 41 80 3c 03 00 75 e3`,
  then `jmp finish`; the slow loop still carries `48 39 d6 73 …` after
  `inc r8`.
- Dynamic instruction estimate on the 22 MiB `wordcount` input (4,352,580
  words, 18,716,093 content bytes): word fixed cost 38 → 42 instructions
  (4-instruction gate per word), content byte 10 → 8 (refill branch removed).
  Total **352,558,970 → 332,537,104 instructions (−20,021,866; −5.68 %)**,
  excluding the negligible slow-path words that start within cap (256 B) of a
  chunk end. Conditional branches: −18,716,093 (one refill check per content
  byte) + 4,352,580 (one gate branch per word) ≈ **−14.36 M net**.

### 87.1 Evidence (PR #594, merged `c83f31c`; timing base `f243f3fa`)

- Timing: same VM (4-vCPU AMD EPYC 9R45, Linux 6.12.123), 5 warmups +
  **101 ABBA-interleaved paired trials**, child CPU time (`ru_utime +
  ru_stime` via `wait4`), stdout sha256 checked against the oracle before
  timing (`wordcount` → `ea05fa9a3f08…`, `sieve` → `c3fc390500d8…`,
  `tiny-cpu` → `9e7de317e61c…`, `fizzbuzz` → `95195a65da8d…`,
  `bytes-upper-loop` → `72cba03e8ecd…`, `compute` → `3746beb60a15…`; identical
  to base, rc=0). Ratio = candidate / base median; paired median = median of
  per-pair candidate/base ratios; base = `main` `f243f3fa`.

| workload | base median (IQR) ms | this PR median (IQR) ms | ratio | paired median | candidate faster |
|---|---:|---:|---:|---:|---:|
| `wordcount` (22 MiB) — **changed** | 12.999 (12.730–13.224) | **12.549 (12.339–12.917)** | **0.9654** | **0.9700** | 87/101 |
| `sieve` (byte-identical) | 204.721 (200.018–207.811) | 206.359 (201.366–209.366) | 1.0080 | 1.0061 | 42/101 |
| `tiny-cpu` (byte-identical) | 38.252 (37.418–39.344) | 38.310 (37.337–39.283) | 1.0015 | 0.9992 | 51/101 |
| `fizzbuzz` (byte-identical) | 5.549 (5.484–5.645) | 5.562 (5.495–5.631) | 1.0023 | 1.0004 | 50/101 |
| `bytes-upper-loop` (byte-identical) | 3.586 (3.495–3.682) | 3.579 (3.487–3.695) | 0.9980 | 1.0020 | 46/101 |
| `compute` control (byte-identical) | 19.243 (19.035–19.470) | 19.247 (19.085–19.599) | 1.0002 | 1.0016 | 47/101 |

  **`wordcount` is 3.5 % faster (ratio 0.9654, paired 0.9700, ≈0.45 ms less
  CPU time; candidate faster in 87 of 101 pairs).** A second independent
  101-pair session reproduced it: 13.045 (12.831–13.270) → 12.671
  (12.513–12.888) ms, ratio 0.9713, paired 0.9725, candidate faster in 86/101
  pairs; the other five (byte-identical) workloads measured 0.9981–1.0106
  ratio (`sieve` 0.9981, `tiny-cpu` 1.0106, `fizzbuzz` 1.0012,
  `bytes-upper-loop` 1.0016, `compute` 1.0046). A base-vs-base self control
  (identical binaries, 51 ABBA pairs) measured `wordcount` ratio 1.0047,
  paired 1.0007 (25/51 faster), `sieve` 1.0141 / 1.0124, `tiny-cpu` 0.9968 /
  1.0037, `fizzbuzz` 1.0011 / 1.0007, `bytes-upper-loop` 1.0090 / 0.9969,
  `compute` 1.0050 / 1.0057 — a noise floor of about ±1.5 %, and the
  `wordcount` gain is ~3 % in both sessions with 86–87/101 pairs faster.
  `sieve`, `tiny-cpu`, `fizzbuzz`, `bytes-upper-loop` and `compute` ELF
  binaries are **byte-identical** to the base build, so those rows are
  noise-floor controls only. Single-VM signal, not a certified benchmark; no
  GCC ratio is claimed.
- #544 harness (`scripts/benchmark_linux.py --htmlk-only --workloads
  wordcount --trials 21 --warmups 3`, single reading, not paired): `.text` 742
  → **787 B**, artifact 1,447 → **1,495 B**, `.data` 319 B unchanged, child
  peak RSS 84 KiB both (base samples 84/84/76, candidate 84/84/84);
  single-reading compile 2.918 → 3.125 ms and child CPU 12.327 → 12.888 ms
  (21-trial reading without ABBA interleaving; the paired ABBA figure above is
  the timing claim). Five alternating sessions of 50 in-process compiles each
  gave base medians 1.541–1.582 ms and candidate medians 1.607–1.671 ms
  (+0.06–0.12 ms per compile).
- Size: only `benchmarks/linux/wordcount.html` changes: `.text` 742 → **787 B**
  (+45), `.data` 319 B unchanged, ELF 1,447 → **1,495 B** (+48); ELF sha256
  `b574e8f3d2d8dd82…` → `ec7f92efa3df108d…`, `.text` sha256
  `91b6e9b3efc5dfa8…` → `651e31da1b7abb5a…`. The other five Linux benchmarks
  plus the `compute` fixture (292/8 B) are byte-identical ELFs. 14
  `examples/algorithms/` programs identical (14/14); whole Linux `examples/**`
  corpus 81 entries (64 compiled + 17 refused) identical; 14 compiled
  `benchmarks/compute/` kernels identical. Ring3 + kernel images/errors over
  `examples/**`: **164/164 identical** (Linux-only; `compile_user_source` /
  `compile_kernel_source` never enter the optimizer).
- Correctness: new `tests/test_native_read_word_fast_n280.py` — **18 tests, 19
  subtests**: encodings (gate bytes present once, fast loop is exactly the
  8-instruction body with no `cmp rsi, rdx`, slow loop keeps the per-byte
  refill check, two cap-check loops and two cursor checks in `wordcount`);
  Ring3/kernel never emit the gate (`alu_rr(sub, R9, RCX)` refused by mock;
  spy shows exactly one emission for Linux); deterministic boundary inputs via
  64 KiB-aligned regular-file stdin (`avail == cap` stays on the slow path:
  exact-cap word succeeds, cap+1 content byte faults; `avail == cap + 1` takes
  the fast path: exact-cap succeeds, cap+1 faults); last buffer byte content
  then refill; whitespace-only chunk refill then fast word; word spanning a
  refill boundary with cap 65536; caps 65534/65535/65536; EOF before/at/after
  cap (small and chunk-sized); empty/whitespace-only stdin with and without
  `eof=`; long words beyond cap on fast and slow paths; 16,000 words across
  three refills; word→line→word cursor hand-off at a chunk boundary; 22 MiB
  `wordcount` benchmark oracle (`ea05fa9a3f08…`); `htmlk.py run --native` CLI
  boundary probe (success and OUT_OF_RANGE). Every boundary probe runs both
  `--native` and the generated-C oracle (`gcc -std=c11 -O2 -Wall -Wextra
  -Werror`) and compares exit status, stdout and stderr.
- PR local: `pytest tests/test_native_read_word_fast_n280.py
  tests/test_native*.py -q` (gcc on `PATH`) — **1,107 passed, 7 skipped, 2,314
  subtests passed**; `python3 scripts/test_native_linux.py` — **ALL NATIVE
  PROOFS PASS**; `pytest tests/test_benchmark_linux.py
  tests/test_benchmark_compute.py -q` — 27 passed, 4 skipped, 63 subtests
  passed; `python3 scripts/test_native_fuzz.py --cases 200 --seed 20261214` —
  200 compared, 0 refused, 46 runtime faults agreed by both backends; a
  dedicated `read_word` differential fuzz (not committed) — 250 random cases
  across 13 caps (1, 2, 3, 4, 7, 8, 15, 16, 17, 31, 32, 64, 100) on echo and
  strict readers, inputs placed around 64 KiB chunk edges with whitespace
  runs, high/control bytes and over-cap words, regular-file stdin with every
  5th case piped — **0 mismatches, 117 runtime faults agreed with the C
  oracle**; mutation check: inverting the gate condition (`jbe` → `jae`) is
  caught by 19 failures in the new suite; `.agents/check_standards.py .` PASS;
  `scripts/check_docs.py` OK; `scripts/roadmap.py --check` valid.
- PR #594 CI on head `db7c5911`: 17 checks — 13 success, 4 skipped, 1 neutral,
  0 failed; `Full compiler, kernel, and site validation` run `53199373978`
  (job `164742761443`) success (12m 19s), plus `test`, CodeQL (aggregate plus
  actions / c-cpp / javascript-typescript / python), Gitleaks, Agent
  standards integrity, Dependency review and both Change scope checks;
  skipped: `Markdown-only documentation validation`, `Static site validation`,
  `Homepage ownership metadata validation`, Sourcery review; cubic neutral.
- Baseline: the #594 timing base `f243f3fa` already includes N2.79
  (`efdcd00` is an ancestor); the intervening merges are #587 (N2.79
  follow-up hardening), #585 (`<switch>` frontend literal fix) and docs/fuzz
  only, so the 0.9654 ratio is incremental on top of N2.79; no chained
  cumulative claim is made here.

### 87.2 Not claimed

- No GCC ratio; no cross-host, kernel or Ring3 timing. The gain is measured
  on one VM on one host; only `wordcount` changes binary among the six Linux
  workloads.
- QEMU Ring3 / kernel boot gates were not run in the PR #594 sandbox;
  CI full-validation ran them (run `53199373978` success). Ring3/kernel byte
  identity covers the codegen boundary.
- The fast path only runs when the remaining buffered bytes strictly exceed
  cap at the first content byte of a word; words starting within cap (256 B)
  of a 64 KiB chunk end, `avail == cap`, tiny buffers and boundary cases keep
  the N2.71 slow loop.
- The trade-off is +45 B `.text` (+48 B ELF) on `wordcount` and +0.06–0.12 ms
  per in-process compile across five alternating sessions of 50 compiles.

## 88. N2.81 — non-zero `<for>` index counter aliasing and in-place magic-mod-zero compare (2027-01-02)

Linux-only measured speedup that shrinks `benchmarks/linux/fizzbuzz.html` by
27 B of `.text` and leaves every other Linux benchmark unchanged
(`compiler/native_x86.py`, `+51/−17`; new
`tests/test_native_for_index_alias_n281.py`, 15 tests / 14 subtests;
`tests/test_native_perf_n2.py`, `+17/−8`; PR #601, merged 2027-01-02 19:05 KST
/ 2027-01-02 10:05 UTC at `ab43965`; timing base `main` `996f57e`, rebased onto
the docs-only `237d5b5` which does not touch compiler or tests). Inside the
existing `_optimize_operands` gate so Ring3 and kernel images are byte-identical
(164/164 example hashes).

- Where: N2.42/N2.69 aliased a `<for>` index to the hidden counter register only
  when `from` was zero, because the counter always ran `0..count-1` and the
  visible index was `counter + first`. A non-zero start therefore kept an index
  stack slot and copied `LEA home+first -> slot` at the top of every iteration
  (fizzbuzz's `from=1` loop: 27 instructions per plain iteration).
- Non-zero alias: `_for_index_alias_bound(node)` returns the exclusive bound
  `first + count` when the start is a non-negative literal whose bound still
  fits the sign-extended imm32 compare (`<= 0x7FFFFFFF`); otherwise it returns
  `None` and the loop keeps the 0-based counter and the `LEA + store` index
  copy unchanged. `_loop_index_alias_homes` now accepts any such literal start
  (previously only `None`/`0`), so the index binding names the counter register
  for the whole body.
- `_emit_repeat` initialises an aliased counter with `first` (`MOV r32, imm` →
  compact `PUSH imm8; POP r64` for small starts), compares against
  `first + count` at the head (non-rotated) and at the bottom (rotated), and
  still refuses the alias when the body writes the index
  (`_binding_written`). The index copy block is skipped as before because the
  index is register-resident. `_emit_sse2_bytes_sum_repeat` accepts a non-zero
  `plan.start` together with an alias home (it already initialised and exited
  the index register for non-zero starts); the scalar final index value
  `start + count` equals the aliased counter's exit value.
- In-place mod-zero compare: the magic-reciprocal `x % d == 0` / `!= 0` test
  (`_emit_magic_mod_zero_test`) compares a register-homed dividend **in place**
  (`CMP home, RDX`) after `MUL/SHR/IMUL` instead of copying it back through
  `RAX` first. Those three instructions leave every home register untouched
  and `CMP` is symmetric for equality, so `ZF` is unchanged. This removes the
  last reload on the fizzbuzz modulo checks (3 instructions per iteration).
- fizzbuzz loop disassembly (new): `PUSH 1; POP RBX` init, bound
  `CMP RBX, 0xF4241`, and each check
  `MOV RAX, RBX; MUL r; SHR RDX, s; IMUL RDX, RDX, d; CMP RBX, RDX; JNE`.
- Dynamic instruction counts (fizzbuzz, static path trace, 1,000,000
  iterations): per 15 numbers the loop runs **384 → 330 instructions**
  (−54, −14.06 %; FizzBuzz 16→14, Fizz 23→20, Buzz 30→26, plain 27→23),
  average 25.6 → 22.0 per iteration; over the full run **−3.6 M loop
  instructions** (25.6 M → 22.0 M). The loop prologue count is unchanged
  (`XOR EBX,EBX` + `ADD RSP,-16` become `PUSH 1; POP RBX` + no `ADD RSP`
  because the index slot — and with it the whole frame — is gone).

### 88.1 Evidence (PR #601, merged `ab43965`; timing base `996f57e`)

- Timing: same VM (4-vCPU AMD EPYC 9R45, Linux 6.12.123), 5 warmups +
  **101 ABBA-interleaved paired trials**, child CPU time (`ru_utime +
  ru_stime` via `wait4`), stdout sha256 checked before timing (`wordcount` →
  `ea05fa9a3f08…`, `sieve` → `c3fc390500d8…`, `tiny-cpu` → `9e7de317e61c…`,
  `fizzbuzz` → `95195a65da8d…`, `bytes-upper-loop` → `72cba03e8ecd…`,
  synthetic byte-identical `compute` control → `3746beb60a15…`; identical
  between base and candidate, rc=0). Ratio = candidate / base median; paired
  median = median of per-pair candidate/base ratios; base = `main` `996f57e`.

| workload | base median (IQR) ms | this PR median (IQR) ms | ratio | paired median | candidate faster |
|---|---:|---:|---:|---:|---:|
| `fizzbuzz` — **changed** | 5.516 (5.448–5.623) | **5.438 (5.348–5.528)** | **0.9859** | **0.9807** | **84/101** |
| `wordcount` (byte-identical) | 12.295 (12.033–12.506) | 12.150 (11.886–12.455) | 0.9882 | 0.9931 | 60/101 |
| `sieve` (byte-identical) | 197.129 (194.584–200.824) | 197.095 (192.579–202.143) | 0.9998 | 1.0009 | 49/101 |
| `tiny-cpu` (byte-identical) | 36.787 (35.903–37.819) | 36.750 (35.834–37.831) | 0.9990 | 1.0067 | 46/101 |
| `bytes-upper-loop` (byte-identical) | 3.566 (3.503–3.688) | 3.578 (3.486–3.710) | 1.0034 | 1.0011 | 48/101 |
| `compute` control (byte-identical) | 18.844 (18.721–19.258) | 18.944 (18.682–19.322) | 1.0053 | 1.0036 | 46/101 |

  **`fizzbuzz` is 1.4 % faster (ratio 0.9859, paired 0.9807; candidate faster
  in 84 of 101 pairs).** A second independent 101-pair session reproduced it:
  base 5.263 (5.206–5.350) → candidate **5.189 (5.128–5.260) ms**, ratio
  **0.9859**, paired **0.9837**, candidate faster in **81/101** pairs; the
  byte-identical workloads measured `wordcount` 0.9975 / paired 0.9989
  (52/101), `sieve` 0.9972 / 1.0012 (48/101), `tiny-cpu` 1.0150 / 1.0005
  (48/101), `bytes-upper-loop` 1.0020 / 0.9988 (51/101), `compute` 1.0012 /
  1.0015 (47/101). A base-vs-base self control (identical binaries, 51 ABBA
  pairs) measured paired medians 0.9935–1.0062 (`fizzbuzz` ratio 1.0011 /
  paired 1.0017, 25/51 faster; `wordcount` 1.0003 / 1.0047; `sieve` 0.9985 /
  1.0062; `tiny-cpu` 1.0047 / 1.0015; `bytes-upper-loop` 0.9997 / 0.9935;
  `compute` 0.9951 / 0.9972) — a paired noise floor of about ±0.7 %, and
  fizzbuzz's −1.4 to −1.9 % gain is faster in 81–84/101 pairs in both
  sessions.
- NOP-alignment shift check (fizzbuzz): a NOP slide of 0..15 bytes was
  prepended to `.text` (labels and fixups shifted to match; stdout hash
  unchanged at every shift) and each shift pair was measured with 41 ABBA
  pairs. The candidate was faster at **all 16 shifts**: ratio 0.9793–0.9907,
  paired median 0.9769–0.9885, faster in 30–37 of 41 pairs at every shift,
  so the gain is not an alignment artifact.
- #544 harness (`scripts/benchmark_linux.py --htmlk-only --workloads fizzbuzz
  --trials 21 --warmups 3`, single reading, not paired): child CPU 5.186 →
  **5.081 ms**, wall 5.138 → **5.070 ms**, compile 2.427 → 2.442 ms, child
  peak RSS **76 KiB both**, `.text` 436 → **409 B**, artifact 1,075 →
  **1,051 B**. Five alternating sessions of 50 in-process compiles each: base
  overall median 1.112 ms, candidate 1.098 ms (min 1.024 / 1.010) — compile
  time unchanged.
- Size: `benchmarks/linux/fizzbuzz.html` `.text` 436 → **409 B** (−27),
  `.data` 251 B unchanged, ELF 1,075 → **1,051 B** (−24); ELF sha256
  `18f4c1e657e35f17…` → `f1a1da342e463d11…`, `.text` sha256
  `3e725e3f99bf0852…` → `16ffc960d0c6cdc8…`. Linux `examples/**` corpus (81
  entries: 64 compiled + 17 refused): **62 compiled entries identical, 2
  changed**, 17 refusals identical — `examples/algorithms/bitset-sieve.html`
  (`<for name="p" from="2" to="11">` aliases now): `.text` 493 → 479 B,
  `.data` 208 B unchanged, ELF sha256 `f1c0671feffc8293…` →
  `e42f07d46b600207…` (all 128 native sieve cases match the Python oracle);
  `examples/user-programs/html-long-loop.html` (`<for name="k" from="1"
  to="10">`): `.text` 400 → 388 B, `.data` 239 B unchanged, ELF sha256
  `4cb2681764df36be…` → `f7e2c5d54772edb5…` (`scripts/test_native_linux.py`
  passes with the expected stdout). The other four Linux benchmarks
  (`wordcount`, `sieve`, `tiny-cpu`, `bytes-upper-loop`) plus the
  byte-identical synthetic `compute` control are byte-identical ELFs; 14
  `examples/algorithms/` programs: 13 identical + `bitset-sieve` above; 14
  compiled `benchmarks/compute/` kernels identical; Ring3 + kernel
  images/errors over `examples/**`: **164/164 identical** (Linux-only;
  `compile_user_source` / `compile_kernel_source` never enter the optimizer;
  a mock test proves `_loop_index_alias_homes` is never called for them).
- Correctness: new `tests/test_native_for_index_alias_n281.py` — **15 tests,
  14 subtests**: bound helper range (`None/0/1/2`, `0x7FFFFFFF` boundary
  accepted, `0x80000000` / `10**12` / `-1` declined); frame assignments
  (small non-zero start maps `registers[index]` to the counter register with
  no index slot; zero start unchanged; written index, bound above imm32 and
  negative IR start decline; SSE2 byte-sum `<for>` with non-zero start keeps
  the vector loop and needs no index slot; small non-vector bytes sum
  parity); native ↔ C parity (`gcc -std=c11 -O2 -Wall -Wextra -Werror`) for
  continue/break, nested non-zero loops, array indexing by aliased index,
  calls in the loop, a 10×7 first/count matrix (0..4096 × 1..17), and 8
  seeded randomized programs; Ring3/kernel boundary (`_loop_index_alias_homes`
  refused by mock, images match; non-Linux frame has no registers/counters
  and keeps the index slot); fizzbuzz pins: `.text` 409 B, `.data` 251 B,
  `PUSH 1; POP RBX`, no `XOR EBX,EBX`, bound `CMP RBX, 0xF4241`, exactly
  three `CMP RBX, RDX`, no index store/reload, no `LEA 1(rbx)`, and the full
  1,000,000-line output equals `scripts.benchmark_linux.oracle("fizzbuzz")`.
  `tests/test_native_perf_n2.py` minimal pinned-byte updates (4 tests): the
  two N2.31 index-store-forward tests now use a start whose bound exceeds
  `0x7FFFFFFF` to keep exercising the slot path; the N2.42 non-zero-start
  test asserts the N2.81 alias (`PUSH 2; POP home`, no slot store); the N2.70
  magic-mod-zero test asserts the in-place `CMP RDI, RDX` and one
  `MOV RAX, RDI`.
- PR local: `pytest tests/test_native*.py -q` — **1,134 passed, 1 skipped,
  2,463 subtests passed**; `python3 scripts/test_native_linux.py` — **ALL
  NATIVE PROOFS PASS**; `python3 scripts/test_native_fuzz.py --cases 250
  --seed 20270102` — **250 compared, 0 refused**, every compared program
  matched the C backend (250 N2.79 versioned loops exercised); a targeted
  differential fuzz (not committed) — 3 seeds × 1,000 generated programs
  (random small non-zero `<for>` starts/counts, modulo-zero branches, nested
  loops, break/continue, arrays, helper calls, boundary starts at/above
  `0x7FFFFFFF`) compared native against the C backend (`gcc -O0`) — **3,000
  compared, 0 refused, 0 mismatches** (coverage over seed 1: 969/1,000
  programs contain at least one aliased loop; 1,110 of 1,141 indexed loops
  aliased, the rest declined boundary/written-index loops);
  `tests/test_bitset_rle_examples.py` native subtests: 4 passed, 154
  subtests passed (its C-backend subtests and other tests that need
  `-fsanitize=undefined` or extra reference toolchains fail identically on
  the base worktree with this environment's musl-only GCC — not related);
  `python3 .agents/check_standards.py .` PASS; `scripts/roadmap.py --check`
  valid; `scripts/check_docs.py` OK; `git diff --check` clean.
- PR #601 CI on head `e3c4fcd1`: 17 checks — 12 success, 4 skipped, 1 neutral,
  0 failed; `Full compiler, kernel, and site validation` run `53280263207`
  (job `165001197430`) success (15m 53s), plus `test`, CodeQL (aggregate plus
  actions / c-cpp / javascript-typescript / python, run `53280263341`),
  Gitleaks (run `53280263355`), Agent standards integrity (run
  `53280263221`), Dependency review (run `53280263197`) and both Change scope
  checks; skipped: `Markdown-only documentation validation`, `Static site
  validation`, `Homepage ownership metadata validation`, Sourcery review;
  cubic neutral.
- Baseline: the #601 timing base `main` `996f57e` already includes N2.80
  (`c83f31c`); the branch was rebased onto the docs-only `237d5b5`, which
  does not touch compiler or tests, so the 0.9859 ratio is incremental on top
  of N2.80; no chained cumulative claim is made here.

### 88.2 Not claimed

- No GCC ratio; no cross-host, kernel or Ring3 timing. The gain is measured on
  one VM on one host; only `fizzbuzz` changes binary among the six Linux
  workloads.
- QEMU Ring3 / kernel boot gates were not run in the PR #601 sandbox; CI
  full-validation ran them (run `53280263207` success). Ring3/kernel byte
  identity covers the codegen boundary.
- The non-zero alias only applies to a non-negative literal start whose
  `first + count` fits the sign-extended imm32 compare (`<= 0x7FFFFFFF`);
  larger bounds, negative/IR-dynamic starts and loops whose body writes the
  index keep the 0-based counter and index slot.
- No docs change in PR #601; this section is the docs sync.

## 89. N2.82 — `read_line` fast-path scanner for Linux line reads (2027-01-02)

Linux-only measured speedup that grows only the two Linux `<read mode="line">`
examples by 267 B of `.text` (+256 B `.data` classifier table) and leaves every
other program unchanged (`compiler/native_x86.py`, `+216/−33`; new
`tests/test_native_read_line_fast_n282.py`, 15 tests / 38 subtests; PR #609,
merged 2027-01-02 19:42 KST / 2027-01-02 10:42 UTC at `828edbd`; timing base
`main` `ab43965a`, which is N2.81). Inside the existing `_optimize_operands`
gate so Ring3 and kernel images stay byte-identical (164/164 example hashes).

- Where: the Linux `<read mode="line">` helper (`read_line`). The N2.70
  `_emit_read_line` still called `stdin_getc` and a store stub for every byte
  (~25 instructions and four call/ret per byte). N2.82 gives the line helper
  the same register-cursor structure N2.71/N2.80 proved for `read_word`: the
  stdin cursor (`RSI`), its end (`RDX`), the destination buffer (`RDI`), cap
  (`RCX`) and a 256-entry classifier table (`R11`; `0` content, `1` CR, `2`
  LF) stay in registers for the whole call, and `stdin_getc` refills the
  buffer once per 64 KiB.
- Gate: a line has one-byte lookahead for CR, so the fast path is gated on the
  remaining capacity. With `RAX` the current byte, `RSI` just past it,
  `A = RDX - RSI` buffered bytes after it and `r = cap - n` capacity left, the
  gate requires `A > r`:

  ```
  gate (entry, before the first byte):
    mov r9, rdx ; sub r9, rsi ; sub r9, 1
    jb  slow_fetch            ; A == 0
    mov r10, rcx ; sub r10, r8
    sub r9, r10 ; jbe slow_fetch

  fast loop (8 instructions per content byte):
    fast_loop: cmp r8, rcx ; jae out_of_range
               mov [rdi+r8], al ; inc r8
               movzx eax, [rsi] ; inc rsi
               cmp byte [r11+rax], 0 ; je fast_loop
  ```

  Every byte the cap check accepts stores one byte (`n += 1`, `r -= 1`), and
  every byte that does not store ends the line (LF, or CR followed by LF). So
  `A > r` guarantees that the next fetch and a CR lookahead stay inside the
  buffer until the line ends or the cap check faults. The gate ends in `SUB` +
  `JBE`, so a borrow (`A < r`), equality (`A == r`) or a huge dynamic cap takes
  the slow loop and no `cap + 2` is ever formed. The first byte is fetched only
  after the gate passes; after a `stdin_getc` refill in `slow_refill` the
  helper reloads `RSI/RDX/RDI/RCX/R11` and re-applies the gate (without the
  `-1`) with the refilled byte already in `RAX`.
- Slow loop: the register-cursor loop that checks the buffer end after every
  byte (`cmp rsi, rdx ; jae`) and refills only at a boundary. A CR whose
  lookahead ends the buffer refills through `slow_cr_refill`; a CR at EOF
  stores the CR and then ends the line (same order as the C helper: lookahead
  first, CRLF strip before any cap check, then the cap check, then the EOF
  end). Fault points, consumed terminators, cursor hand-off in `.bss` and exit
  codes are unchanged. `R9`/`R10` are gate scratch only and never live across
  `stdin_getc` (which preserves `R8–R10`).
- Disassembly of the new helper (a Linux `<read mode="line">` program): entry
  gate `49 89 d1 49 29 f1 49 83 e9 01 72 67 49 89 ca 4d 29 c2 4d 29 d1 76 5c`,
  fast loop
  `49 39 c8 0f 83 … 42 88 04 07 49 ff c0 0f b6 06 48 ff c6 41 80 3c 03 00 74 e3`,
  fast CR
  `0f b6 06 48 ff c6 41 80 3c 03 02 0f 84 … 49 39 c8 0f 83 … 6a 0d 41 59 46 88 0c 07 49 ff c0 eb aa`,
  then the slow loop with `48 39 d6 73 …` after `inc r8`.
- Instruction-count estimate on the 16 MiB cap-256 input (206,158 lines,
  16,530,060 content bytes, 41,083 CRLFs): the per-content-byte loop drops
  from ~25–26 instructions and four call/ret to 8 instructions and no calls;
  each line adds an 8-instruction gate and 2–4 classification instructions,
  each CRLF ~8, and ~6 % of buffer-tail lines fall back to the slow register
  loop. That is roughly **430 M → ~140 M executed instructions** in the
  helper (order of magnitude, not measured by perf counters).

### 89.1 Evidence (PR #609, merged `828edbd`; timing base `ab43965a`)

- Timing: `benchmarks/linux/` has no line-reading workload and the PR does not
  touch it; a dedicated harness outside the repo builds two realistic
  line-reading programs from HTMLK sources — `linecount256` (bytes cap 256)
  and `linecount4096` (cap 4096): each loops `read mode="line" eof=...` and
  accumulates line count, total bytes and a running
  `acc = acc * 31 + n + buf[0]`, then prints the three totals. Input: **16 MiB
  mixed-line input** (`16,777,301` bytes, `206,158` lines: `165,075` LF and
  `41,083` CRLF, mostly 20–120-byte printable ASCII lines, empty lines,
  200–260-byte lines, 1 KiB lines; the cap-256 workload uses a variant whose
  longest line is 250 bytes). Both programs produce identical stdout sha256
  from base and candidate (`linecount256` → `5309bd052fc6…`, `linecount4096`
  → `6ffc9da69898…`, rc=0). Same VM (4-vCPU AMD EPYC 9R45, Linux 6.12.123),
  5 warmups + **101 ABBA-interleaved paired trials**, child CPU time
  (`ru_utime + ru_stime` via `wait4`). Ratio = candidate / base median; paired
  median = median of per-pair candidate/base ratios; base = `main` `ab43965a`.

| workload | base median (IQR) ms | this PR median (IQR) ms | ratio | paired median | candidate faster |
|---|---:|---:|---:|---:|---:|
| `linecount256` (16 MiB, cap 256) — **changed** | 40.949 (40.314–41.592) | **8.768 (8.567–9.020)** | **0.2141** | **0.2142** | **101/101** |
| `linecount4096` (16 MiB, cap 4096) — **changed** | 40.657 (40.187–41.395) | **8.694 (8.495–8.895)** | **0.2138** | **0.2125** | **101/101** |
| `fizzbuzz` (byte-identical control) | 5.533 (5.422–5.619) | 5.521 (5.428–5.643) | 0.9978 | 0.9991 | 51/101 |
| `wordcount` (byte-identical control) | 12.691 (12.387–12.932) | 12.647 (12.450–12.932) | 0.9965 | 1.0040 | 42/101 |
| `compute` 20M-loop control (byte-identical) | 19.765 (19.530–20.042) | 19.876 (19.510–20.058) | 1.0056 | 1.0042 | 41/101 |

  **Both line readers are about 4.7× faster (ratio 0.214, paired 0.213–0.214;
  faster in 101/101 pairs).** A second independent 101-pair session reproduced
  it: `linecount256` base **39.468 (38.805–40.047) → 8.277 (8.102–8.492) ms**,
  ratio **0.2097**, paired **0.2094**, **101/101** faster; `linecount4096`
  base **39.674 (39.098–40.168) → 8.470 (8.323–8.691) ms**, ratio **0.2135**,
  paired **0.2126**, **101/101** faster; the three byte-identical controls
  measured 0.9973–1.0063 ratio in that session (`fizzbuzz` 1.0055, `wordcount`
  0.9973, `compute` 1.0063). A base-vs-base self control (identical binaries,
  51 ABBA pairs) measured `linecount256` ratio 0.9856 / paired 0.9950
  (29/51), `linecount4096` 0.9984 / 1.0032, `fizzbuzz` 1.0002 / 0.9971,
  `wordcount` 0.9921 / 1.0048, `compute` 1.0020 / 1.0019 — a noise floor of
  about ±1.5 %, far outside the ~4.7× gain.
- NOP-alignment shift check: a `0x90` slide of 0–15 bytes prepended to `.text`
  for both base and candidate, 31 ABBA pairs per shift: every one of the 16
  alignments has **31/31** pairs faster; ratios range **0.1772–0.2174**
  (median 0.1996). Base drifts 38.2–46.7 ms with alignment while the
  candidate stays 8.0–8.6 ms.
- Size / memory / compile time:

| workload | `.text` | `.data` | ELF | text sha256 (base → PR) |
|---|---:|---:|---:|---|
| `linecount256` (harness) | 700 → **967** (+267) | 63 → **319** (+256) | 1,151 → **1,671** (+520) | `a5f781da3bed…` → `89298b723a55…` |
| `linecount4096` (harness) | 702 → **969** (+267) | 63 → **319** (+256) | 1,151 → **1,679** (+528) | `10a3e31e911a…` → `90b1f1ec21d3…` |
| `examples/read-lines-count.html` | 669 → **936** (+267) | 63 → **319** (+256) | 1,119 → **1,639** (+520) | `cbda1baf6dd6…` → `c290e0178584…` |
| `examples/read-line-words-upper.html` | 854 → **1,121** (+267) | 90 → **346** (+256) | 1,330 → **1,858** (+528) | `e1390fd0fbc4…` → `21adafe0324e…` |

  The +256 `.data` bytes are the `INPUT_LINE_TABLE` blob, emitted only for
  Linux programs that use `<read mode="line">`. Peak RSS (`/proc/<pid>/status`
  `VmHWM` probe, 5 probes each): `linecount256` base 84 KiB
  (84/84/84/84/84), PR 80–84 KiB; `linecount4096` base 88 KiB, PR 84–88 KiB —
  unchanged within probe granularity (the `.bss` buffers were already
  present). In-process compile time (`linecount256` source, 5 alternating
  sessions × 50 compiles): base median **1.893 ms** → PR **2.147 ms**
  (+0.25 ms per compile; the helper emits ~390 more bytes of code plus the
  table).
- Corpus bytes: Linux benchmarks (5) + `compute` fixture: **byte-identical** —
  `fizzbuzz` `f1a1da342e46…`, `wordcount` `ec7f92efa3df…`, `sieve`
  `50d7cee519fc…`, `tiny-cpu` `fd85c73d3ac9…`, `bytes-upper-loop`
  `eb8903168a08…`, `compute` `aa1388cb434f…`. 14 `examples/algorithms/`
  programs: identical (14/14); 14 compiled `benchmarks/compute/` kernels:
  identical. Linux `examples/**` corpus: 81 entries, 64 compiled + 17 refused
  — 62/64 compiled entries byte-identical; exactly the 2 `read_line` examples
  change (`examples/read-lines-count.html`, `examples/read-line-words-upper.html`),
  by the sizes above; every other entry and every refusal diagnostic is
  identical. Ring3 + kernel images/errors over `examples/**`: **164/164
  identical** (`compile_user_source` / `compile_kernel_source` never enter the
  optimizer).
- Correctness: new `tests/test_native_read_line_fast_n282.py` — **15 tests, 38
  subtests**: encodings (`INPUT_LINE_TABLE` — 256 bytes, 254 content + CR=1 +
  LF=2 — in `.data`, entry gate + `SUB R9,1`/`JB` tail emitted once, refill
  gate emitted once, fast loop is exactly the 8-instruction body with no
  `cmp rsi, rdx`, fast CR block — lookahead, LF classify, cap check,
  `PUSH 13/POP R9` store, jump —, slow loop keeps the per-byte buffer-end
  check and the two rel8 CR cap-check stores; five capacity checks — 2 rel32
  fast, 3 rel8 slow —, two buffer-end checks; a `read_word` program emits none
  of it); Ring3/kernel never emit the gate (`SUB R10, R8` refused by mock;
  spy shows exactly two emissions for one Linux line reader); deterministic
  boundary inputs through 64 KiB-aligned regular-file stdin (`avail == cap +
  1` stays on the slow path and `avail == cap + 2` takes the fast path — LF /
  CRLF / EOF / lone CR / over-cap content at the chunk edge —, CRLF split
  across a refill (`slow_cr_refill`), CR CR LF and CR CR across the edge, CR
  at the chunk's last byte followed by content / EOF, CR at `n == cap`
  followed by LF (ok) vs content or EOF (fault), cap−1/cap/cap+1 around CR
  and LF on the fast path, empty and terminator-only stdin with and without
  `eof=`, high bytes `0x80..0xFF` and NUL as content, caps 65534 (fast,
  terminator on the last two buffer bytes), 65535 and 65536 (slow, line
  spanning a full buffer + refill), a line crossing the boundary at cap 4096,
  18,000 lines across three refills, word→line→line→word cursor hand-off at a
  chunk boundary, `htmlk.py run --native --json` boundary probe (success and
  OUT_OF_RANGE)); every boundary probe runs both `--native` (`compile_source`)
  and the generated-C oracle (`compile_html(target="linux")` + `gcc -std=c11
  -O2 -Wall -Wextra -Werror`), comparing exit status, stdout and stderr, with
  expected outputs also from an independent Python model in the test.
- PR local: `pytest tests/test_native*.py -q` (gcc on `PATH`) — **1,143
  passed, 7 skipped, 2,458 subtests passed**; `python3
  scripts/test_native_linux.py` — **ALL NATIVE PROOFS PASS**; `python3
  scripts/test_native_fuzz.py --cases 200 --seed 20270102` — **PASS** (200
  compared, 0 refused, 99 runtime faults agreed); related suites
  (`test_read_text`, `test_string_literals`, `test_compiler_semantics`,
  `test_native_io_buffering`, `test_bytes_ref_params`, `test_read_arg`,
  `test_target_parity`, `test_benchmark_linux`, `test_benchmark_compute`, new
  suite): 224 passed, 9 skipped, 797 subtests passed (the one failure is
  environmental and unrelated:
  `test_target_parity.py::RuntimeOracleTests::test_struct_edge_semantics_match_the_native_backend`
  needs Node.js for the browser HKEX oracle — `RuntimeError: Node.js is
  required for the browser x86-64 backend`; its native-linux subtests
  passed); a dedicated `read_line` differential fuzz (not committed; harness
  outside the repo) — **4,411 cases** seed 20270102 (1,066 deterministic +
  3,300 random + 45 chunked-pipe writes) plus 2,411 cases seed 7 and 2,411
  cases seed 20270103 — **0 mismatches** across candidate native,
  generated-C oracle, base native (deterministic matrix + sampled random) and
  an independent Python model (programs: echo loop, count loop, single read
  with/without `eof=`, strict 3-read, mixed line/word; caps 1–100, 4096,
  65535, 65536; coverage empty stdin, LF/CRLF/lone CR, `CR CR LF`,
  cap−1/cap/cap+1, 4 KiB and 64 KiB chunk edges, CRLF split across refills,
  chunked pipes, high/control bytes `0x00..0xFF`, EOF mid-line, repeated
  reads until EOF); mutation check: changing the entry gate `jbe` → `jb`
  (allowing `avail = cap + 1` into the fast path) is caught by **2 failures**
  in the new suite; `python3 .agents/check_standards.py .` PASS; `git diff
  --check` clean; `python3 scripts/check_docs.py` OK; `python3
  scripts/roadmap.py --check` valid.
- PR #609 CI on head `642c9e7a`: 17 checks — 12 success, 4 skipped, 1 neutral,
  0 failed; `Full compiler, kernel, and site validation` run `53284227578`
  (job `165013783669`) success (16m 8s), plus `test`, CodeQL (aggregate plus
  actions / c-cpp / javascript-typescript / python, run `53284227587`),
  Gitleaks (run `53284227640`), Agent standards integrity (run
  `53284227577`), Dependency review (run `53284227560`) and both Change scope
  checks; skipped: `Markdown-only documentation validation`, `Static site
  validation`, `Homepage ownership metadata validation`, Sourcery review;
  cubic neutral.
- Baseline: the #609 timing base `main` `ab43965a` is the N2.81 merge
  (`#601`), so the ~4.7× line-reading gain is incremental on top of N2.81;
  no chained cumulative claim is made here.

### 89.2 Not claimed

- No GCC ratio; no cross-host, kernel or Ring3 timing. The gain is measured on
  one VM on one host; only the two `<read mode="line">` examples change binary
  in the Linux `examples/**` corpus, and the `benchmarks/linux/` workloads are
  byte-identical.
- QEMU Ring3 / kernel boot gates were not run in the PR #609 sandbox; CI
  full-validation ran them (run `53284227578` success). Ring3/kernel byte
  identity covers the codegen boundary.
- The fast path only runs when `avail > cap` at the entry gate; `avail <= cap`,
  boundary cases and ~6 % of buffer-tail lines fall back to the slow register
  loop.
- The trade-off is +267 B `.text` (+256 B `.data`, +520–528 B ELF) on
  programs that use `<read mode="line">` and +0.25 ms per in-process compile
  on `linecount256`.
- No `docs/`, `benchmarks/`, `examples/` or `site/` change in PR #609; this
  section is the docs sync.

## 90. N2.83 — home a proven-safe bounded-shift counter in RCX (2027-01-02)

Linux-only measured speedup that shrinks `benchmarks/linux/sieve.html` by 13 B
of `.text` (16 B ELF) and leaves every other Linux benchmark unchanged
(`compiler/native_x86.py`, `+564/−4`; new
`tests/test_native_shift_counter_rcx_n283.py`, 24 tests / 4 subtests; 2 files
+1,100/−4; PR #621, merged 2027-01-02 21:24 KST / 2027-01-02 12:24 UTC at
`caf5ba24e59bd23befc9f03372c0991a9720048d`; timing base `main` `151e9285`,
with the intervening #617, #618, #620 and docs-only `fc9c215` merges not
touching `compiler/native_x86.py`). Inside the existing `_optimize_operands`
gate so Ring3 and kernel images stay byte-identical (164/164 example hashes).

- Where: a loop that shifts by `v % 64` (or `v & 63`) must put the count in
  `CL`. With `v` in a stack slot or a callee-saved home, every shift first
  copies it into `RCX` (`MOV RCX, v`); the sieve marking and counting loops
  did that once per iteration inside a 7- or 12-instruction body. When `v`
  itself lives in `RCX`, `Frame.load(RCX, v)` emits nothing and
  `SHL/SHR RAX, CL` reads the home directly, while `CMP RCX, home` /
  `ADD RCX, home` / `INC RCX` keep the counter there for the whole loop.
- Pass and safety proof (`_shift_counter_homes`): RCX is this backend's most
  heavily used scratch register, so the pass grants the home only when a
  scalar `<let>`'s whole live interval (declaration through last read or
  write, extended over every loop it is live across) is proven free of every
  emitter that writes RCX for its own use:
  - `_rcx_safe_expr` accepts only literals, register-homed variables (and the
    counter itself), static `.bss` word loads with a safe index, power-of-two
    `/`/`%` (strength-reduced to shifts/masks; other divisors take the
    magic-reciprocal path that loads RCX), mask `AND` with an imm32 literal,
    and a bounded 64-bit shift whose count is the counter (`v % 64` /
    `v & 63`, with the shift id in the proven `bounded_shifts` set).
  - `_rcx_safe_test` accepts comparisons of those operands and the masked
    single-bit test `(x & mask) == 0`.
  - `_rcx_safe_statement` accepts `<while>` (unbounded), `<if>` (not the
    two-arm select), `<break>`/`<continue>`, scalar `<let>` of a
    literal/variable/product of register homes and imm32 literals,
    `x = x op lit/home` updates, `v = v +/- lit/home` counter updates, and the
    static `.bss` read-modify-write `a[i] = a[i] op y` exactly as N2.78's
    `_emit_flat_read_modify_write` lowers it (index and `y` both proven safe,
    one of its six non-RCX scratch candidates still free; a literal
    statically-in-range index is refused because `_emit_store` takes the
    static element branch instead, and subtraction is refused because it
    loads RCX). A conditional counter/sum pair fold is accepted only when its
    delta is a register home, since the fold otherwise loads the delta
    through RCX.
  - The interval must contain a loop and at least one bounded shift that uses
    the binding as its count, and the binding must be read at least twice.
    Accepted bindings with non-overlapping regions may share RCX (the sieve
    marking counter dies before the counting counter is declared);
    overlapping candidates are taken in read-weight then declaration order.
- Integration: `_make_frame` gains optional default-empty inputs `bss_arrays`
  and `bounded_shifts`, passed from the code generator for the entry and
  function bodies. Direct `_make_frame` callers that do not pass them, and
  Ring3/kernel emission (`register_locals=False`), keep their previous
  allocation byte for byte. The bounded-shift lowering accepts an RCX count
  home even when RAX forwards the same value: `Frame.load(RCX, v)` is a
  no-op, there is no copy to avoid, and the general fallback (which would use
  RCX as scratch) must not be entered. A new `_bounded_shift_counter` helper
  names the counter of the `v % 64` / `v & 63` shape.
- Fuzz-found hole fixed during development: a constant-folded literal index
  on a static array takes `_emit_store`'s static element branch, whose general
  value lowering loads `a[0]` into RCX for an `AND` (it could overwrite the
  RCX counter); that shape is now refused and pinned by a test.
- Disassembly (sieve): marking fast loop, 9 -> **8 instructions**:

      MOV r10, rcx ; SHR r10, 6 ; MOV eax, 1 ; SHL rax, cl ;
      OR [r10*8+0x421028], rax ; ADD rcx, r12 ; CMP rcx, r13 ; JBE

  counting fast loop, 13 -> **12 instructions**:

      MOV rax, rcx ; SHR rax, 6 ; MOV rax, [rax*8+0x421028] ; SHR rax, cl ;
      AND rax, 1 ; DEC rax ; SUB r14, rax ; AND rax, rcx ; ADD r15, rax ;
      INC rcx ; CMP rcx, r13 ; JBE

  Both fast and slow copies of the versioned loops use the RCX homes; the
  remaining `MOV r12, rcx` copies in the binary are the outer `p` bit test
  and the marking `let m = p * p` definition.
- Dynamic instruction count (sieve, n = 100,000,000: 242,570,204 marking
  iterations + 99,999,999 counting iterations): marking 9 -> 8 instructions
  (-11.1 %), counting 13 -> 12 (-7.7 %), **-342.6 M instructions per run**
  (marking 2.183 G -> 1.940 G; counting 1.300 G -> 1.200 G; about -9.8 % of
  the loop instructions).

### 90.1 Evidence (PR #621, merged `caf5ba2`; timing base `151e9285`)

- Timing: `benchmarks/linux/` `sieve` built with base and candidate; same VM
  (4-vCPU AMD EPYC 9R45, Linux 6.12.123-guest-1.2), 5 warmups + **101
  ABBA-interleaved paired trials**, child CPU time (`ru_utime + ru_stime` via
  `wait4`); stdout sha256 checked before timing (`sieve` →
  `c3fc390500d8…`, candidate and base identical, rc=0). Ratio = candidate /
  base median; paired median = median of per-pair candidate/base ratios;
  base = `main` `151e9285`.

| session | workload | base median (IQR) ms | this PR median (IQR) ms | ratio | paired median | candidate faster |
|---|---:|---:|---:|---:|---:|---:|
| 1 | `sieve` — **changed** | 198.539 (193.982–202.764) | **192.379 (188.561–196.197)** | **0.9690** | **0.9765** | **80/101** |
| 2 | `sieve` — **changed** | 208.240 (202.923–214.091) | **202.696 (197.294–206.337)** | **0.9734** | **0.9680** | **78/101** |
| self | `sieve` base vs base | 209.019 (205.012–214.310) | 209.883 (205.589–214.577) | 1.0041 | 1.0041 | 47/101 |

  **Two independent 101-pair sessions both measured `sieve` about 3 % faster
  (ratio 0.9690 / 0.9734, paired 0.9765 / 0.9680; candidate faster in 80/101
  and 78/101 pairs).** A 51-pair control pass over the four byte-identical
  Linux benchmarks measured the noise floor: `bytes-upper-loop` ratio 1.0077
  / paired 1.0099 (20/51), `fizzbuzz` 0.9998 / 0.9956 (29/51), `tiny-cpu`
  1.0016 / 0.9954 (29/51), `wordcount` 1.0055 / 0.9985 (28/51); a second
  51-pair base-vs-base control on `sieve` gave ratio 1.0130 / paired 1.0261
  (19/51).
- NOP-alignment shift check (`sieve`, 0–15 byte `0x90` slides prepended to
  `.text` with labels/fixups shifted; the 16 shifted candidate binaries are
  byte-identical to the production build's, stdout hash unchanged at every
  shift): each shift pair measured with 11 ABBA pairs, candidate faster at
  **all 16 shifts** (ratios 0.9475–0.9997, paired 0.9513–0.9978, 6–10/11):

| shift | ratio (paired) | faster | shift | ratio (paired) | faster |
|---:|---:|---:|---:|---:|---:|
| 0 | 0.9732 (0.9718) | 9/11 | 8 | 0.9644 (0.9628) | 9/11 |
| 1 | 0.9834 (0.9791) | 7/11 | 9 | 0.9475 (0.9513) | 10/11 |
| 2 | 0.9565 (0.9635) | 10/11 | 10 | 0.9648 (0.9582) | 8/11 |
| 3 | 0.9741 (0.9555) | 8/11 | 11 | 0.9890 (0.9682) | 9/11 |
| 4 | 0.9791 (0.9646) | 8/11 | 12 | 0.9627 (0.9724) | 9/11 |
| 5 | 0.9688 (0.9799) | 8/11 | 13 | 0.9834 (0.9873) | 9/11 |
| 6 | 0.9551 (0.9630) | 9/11 | 14 | 0.9895 (0.9978) | 6/11 |
| 7 | 0.9650 (0.9740) | 10/11 | 15 | 0.9997 (0.9848) | 7/11 |

- Size / memory / compile time:

| Workload / corpus | Base `151e928` | N2.83 (`caf5ba2`) | Delta |
|---|---:|---:|---:|
| `sieve` `.text` / `.data` / ELF | 1362 B / 139 B / 1891 B | **1349 B / 139 B / 1875 B** | -13 B / 0 / -16 B |
| `sieve` ELF sha256 | `50d7cee519fc89e5…` | `4a4ed29a1d1f728e…` | changed |
| `bytes-upper-loop`, `fizzbuzz`, `tiny-cpu`, `wordcount` | — | byte-identical ELFs | 0 |
| Linux `examples/**` corpus (86 entries: 69 compiled + 17 refused) | — | **85 identical, 1 changed** (`benchmarks/linux/sieve.html`) | 0 other |
| Ring3 + kernel images/errors over `examples/**` | — | **164/164 identical** (82 + 82, errors included) | 0 |
| `benchmarks/compute/**` kernels | — | **14/14 identical** | 0 |

  `scripts/benchmark_linux.py --htmlk-only --workloads sieve --trials 21
  --warmups 3` (single reading, harness only, not paired): child CPU 212.578
  -> **199.292 ms**, wall 212.666 -> **199.336 ms**, child peak RSS **12,228
  KiB both**, compile 9.546 -> 9.543 ms, `.text` 1362 -> 1349 B, artifact
  1891 -> 1875 B.
- Correctness: new `tests/test_native_shift_counter_rcx_n283.py` — **24 tests,
  4 subtests**: `_bounded_shift_counter` shape helper (`% 64`, `& 63`, `% 63`
  and literal count declined); sieve frame allocation pins (`m` and `k` ->
  RCX, `p/limit/count/sum` unchanged at R12–R15, frame size 16, both loops'
  slots gone) and the default-argument old allocation (`m` -> RBX, `k` -> R12,
  no RCX); disjoint sequential counters share RCX; nested-loop inner counter
  takes RCX while the outer keeps its home; refusals (single read, counter
  read after the loop, call inside the loop, non-power-of-two modulo,
  literal-index static store — the fuzz-found hole —, non-RMW store and
  subtraction RMW, pair increment with a literal delta); Ring3/kernel
  isolation (mock proves `_shift_counter_homes` is never called for
  `compile_user_source`/`compile_kernel_source`), Linux compile does call it
  (non-vacuous), `register_locals=False` never calls it; sieve encodings
  (`.text` 1,349 B, `.data` 139 B, ELF 1,875 B, 8-instruction marking fast
  body and 12-instruction counting fast body byte sequences, no old
  `MOV RCX, RBX` copy, exactly 2 `SHL RAX, CL`, 3 `SHR RAX, CL`, 2 remaining
  `MOV r12 -> rcx`); execution parity (sieve n = 1000 and 10000 against
  `scripts.benchmark_linux.oracle`, whole sieve vs C backend, `% 64` and
  `& 63` count loops, nested-loop program, literal-delta pair refusal,
  print-in-loop refusal — each also compared with the generated-C backend
  (`gcc -std=c11 -O2`) when gcc is available).
- PR local: `pytest tests/test_native*.py -q` — **1,187 passed, 1 skipped,
  2,529 subtests passed** (this environment's musl GCC needs `-static`
  references to run; the same run on the base worktree is 1,163 passed / 1
  skipped / 2,525 subtests, i.e. +24 new tests, no new failures; on a plain
  `PATH` without a runnable gcc both base and candidate show the same 346
  C-reference environment failures and 1,038 passes); `python3
  scripts/test_native_linux.py` — **ALL NATIVE PROOFS PASS**; `python3
  scripts/test_native_fuzz.py --cases 250 --seed 20270102` — **250 compared,
  0 refused**, every compared program matched the C backend (124 shared
  runtime faults, 250 N2.79 versioned loops exercised); `python3
  scripts/test_native_frame_order.py --cases 60` — **PASS**; targeted
  differential fuzz (not committed), 3 seeds × 1,000 generated bitset /
  bounded-shift programs (accepted shapes and near misses): **3,000 compared,
  0 refused, 0 mismatches**, 2,639 programs received at least one RCX home
  (4,057 homes total; 300-case and 100-case pilots also matched). Related
  non-native suites (`test_algorithm_examples`, `test_bitset_rle_examples`,
  `test_benchmark_compute`, `test_linux_input_loops`,
  `test_linux_general_limits`, `test_large_arrays_ref`,
  `test_linux_unbounded_output`, `test_evaluation_order`): no new failures
  against the same base worktree (only `test_sieve_c` fails identically on
  both, C-backend environment). `python3 .agents/check_standards.py .`: PASS;
  `scripts/roadmap.py --check`: valid; `scripts/check_docs.py`: OK;
  `scripts/agent_feature_map.py validate`: 48 features verified; `git diff
  --check`: clean.
- PR #621 CI on head `6175988f`: 17 checks — 12 success, 4 skipped, 1 neutral,
  0 failed; `Full compiler, kernel, and site validation` run `53294717201`
  (job `165046878130`) success (16m 39s), plus `test`, CodeQL (aggregate plus
  actions / c-cpp / javascript-typescript / python, run `53294717205`),
  Gitleaks (run `53294717311`), Agent standards integrity (run
  `53294717185`), Dependency review (run `53294717228`) and both Change scope
  checks; skipped: `Markdown-only documentation validation`, `Static site
  validation`, `Homepage ownership metadata validation`, Sourcery review;
  cubic neutral.
- Baseline: the #621 timing base `main` `151e9285` includes N2.82
  (`828edbd`, an ancestor); the intervening merges (#617 stdlib modules and
  fmt/text helpers, #618 `<switch expr>` byte limit, #620 fmt-app example,
  docs-only `fc9c215`) do not touch `compiler/native_x86.py`, so the ~3 %
  sieve gain is incremental on top of N2.82; no chained cumulative claim is
  made here.

### 90.2 Not claimed

- No GCC ratio; no cross-host, kernel or Ring3 timing. The gain is measured on
  one VM on one host; only `benchmarks/linux/sieve.html` changes binary in the
  Linux `examples/**` corpus, and the other four `benchmarks/linux/`
  workloads are byte-identical.
- QEMU Ring3 / kernel boot gates were not run in the PR #621 sandbox; CI
  full-validation ran them (run `53294717201` success). Ring3/kernel byte
  identity covers the codegen boundary.
- The pass only homes a scalar `<let>` whose whole live interval matches the
  RCX-safe whitelist and that contains a loop with a bounded shift reading it
  as its count and at least two reads; every other loop keeps its previous
  allocation. A conditional counter/sum pair fold needs a register-home delta.
- An earlier candidate from the recon report (tiny-cpu caller-saved nested-`let`
  homes + `MOVZX` for `x & 0xFF`) was measured with the same ABBA/NOP-shift
  protocol and rejected: base 37.740 -> candidate 45.850 ms, ratio 1.2149
  (paired 1.2164, 0/101 faster, 101/101 slower), and slower at 12/16 NOP
  shifts, because that interpreter loop is branch-throughput bound. It was
  reverted and is not part of PR #621.
- The change cuts 13 B `.text` / 16 B ELF on `sieve` with no cost on the other
  benchmarks; no `docs/` change was inside PR #621 — this section is the docs
  sync.

## 91. Correctness fix — halving-search `max=` cap for divisors above two (PR #641, 2027-01-03)

Linux-only correctness fix with **no size or timing claim**
(`compiler/native_x86.py`, `+23/-12`; new `tests/test_native_halving_search_cap.py`;
PR #641). `_halving_search_cap` proves a binary search `<while test="lo < hi"
max="M">` bounded by its own loop test so `_redundant_loop_counters` can drop
the hidden `max=` counter when the derived cap is at or below `max=`.
`_is_halving_midpoint` accepted `lo + (hi - lo) / k` for every `k >= 2`, but the
cap simulation did `span //= 2` per iteration. With `d = hi - lo`,
`hi = mid` leaves `floor(d / k)` (at most half for `k >= 2`) while
`lo = mid + 1` leaves `d - floor(d / k) - 1`, about `(1 - 1/k) * d` for
`k >= 3` — not `d / 2`. For `k >= 3` the proof under-counted iterations, so a
`max=` at or above `floor(log2 d0) + 1` counted as proven, the counter was
stripped, and native ran longer than the `max=` contract and generated C,
printing a different value with no diagnostic. Pre-existing (present before
#632); the post-#632 audit found it as the only 13 mismatches in a 2,000-case
halving fuzz.

Minimal reproducers (k=3 and k=4, always taking the `lo = mid + 1` branch):
`hi=100, max=7` gave generated C `96\n100\n` vs native `100\n100\n` (k=3);
`hi=120, max=10` gave C `115\n120\n` vs native `120\n120\n` (k=4).

`_is_halving_midpoint` is now `_halving_midpoint_divisor`, returning the literal
`k`. `_halving_search_cap` records the divisors of the midpoint bindings used
by accepted `lo = mid + 1` / `hi = mid` writes and simulates
`d <- max(d // k, d - d // k - 1)` over them until `d` reaches 0, under the
same 1,024-step guard. For `k == 2` this equals `d // 2` (unchanged proofs);
for `k >= 3` it yields the true worst case (k=3, hi=100: 10 iterations, not 7;
k=16, hi=1000: 73; k=64, hi=100000: 503) and keeps `max=` when it is smaller.
The change runs only in the Linux `_optimize_operands` path; Ring3 and kernel
emission does not go through it. Rollback: revert this single commit.

### 91.1 Evidence (PR #641, base `6a7fbb5`)

- New `tests/test_native_halving_search_cap.py` — 6 tests / 25 subtests: both
audit reproducers; tight-`max` cases for k=2, 3, 4, 16, 64; completion at cap
and cap+1; the derived-cap boundary (proven at cap, not proven at cap-1); and
two midpoint lets using the slowest divisor. On unpatched `1cf67fb9`: 18 failed
/ 3 passed; with the fix: 6 passed, 25 subtests passed.
- `pytest tests/test_native*.py -q` (4 shards) — 1,208 passed, 1 skipped
(2,554 subtests passed). `python3 scripts/test_native_linux.py` — ALL NATIVE
PROOFS PASS.
- Targeted differential fuzz over k = 2..16 (1,500 cases, seeds 910000..911499):
1,500/1,500 PASS, 0 mismatch, 0 compile error; all 15 divisors covered (84-124
cases each). Same generator on the unpatched baseline pilot (300 cases): 248
PASS / 52 mismatch. The audit's original halving fuzz `gen_halving` (2,000
cases, seeds 800000..801999): 2,000/2,000 PASS (baseline 1,987/2,000 with the
13 k=3/4 mismatches).
- Artifact byte identity over all 85 `examples/**` sources before (`1cf67fb9`)
and after: Linux 64 ELF images, Ring3 35 HKEX images, kernel 23 objects,
generated C 64 programs — 0 hash differences (expected-error entries also
unchanged).
- `python3 scripts/check_docs.py` — OK; `python3 .agents/check_standards.py .`
— PASS; `git diff --check` — clean.
- CI (run [53323018766](https://github.com/Eun-si123/html-kernel-os/actions/runs/53323018766),
  head `3228734`): 17 checks — 12 passed, 5 skipped, 0 failed, including
  **Full compiler, kernel, and site validation** (pass, 14m39s).

### 91.2 Not claimed

- No performance or size claim: the fix only keeps a `max=` counter that was
wrongly removed or leaves existing binaries unchanged.
- QEMU Ring3/kernel boot gates were not run locally; the CI full-validation
lane runs them. Browser and physical hardware evidence: NOT RUN.

## 92. N2.84 — bulk `REP MOVSB` fast path for Linux `<read mode="bytes">` reads (PR #638, 2027-01-03)

Linux-only measured speedup that costs **+83 B `.text` (+80 B ELF)** only on
programs using `<read mode="bytes">` and leaves every other Linux binary
unchanged (`compiler/native_x86.py`, `+97/-4`; new
`tests/test_native_read_bytes_fast_n284.py`, 13 tests / +474; 2 files
+571/−4; PR #638, merged 2027-01-03 01:06 KST / 2027-01-02 16:06 UTC at
`1cf67fb9f027d63ab22f8aef63740071f175dd4b`; timing base `main` `197221fe`, the
branch rebased on `1dc6f51`, which touches no `compiler/` file and leaves all
five benchmark ELFs byte-identical). Inside the existing `_optimize_operands`
gate so Ring3 and kernel images stay byte-identical (84/84 + 84/84 hashes).

- Where: the `<read mode="bytes">` helper (`_emit_read_bytes`) was the last
  old-style reader — it called `stdin_getc` for every byte (a call/ret plus
  the `.bss` cursor load, end compare, load, increment and store) and stored
  each byte through `MOV RDX,[rbp-8] ; LEA RDX,[RDX+R8] ; MOV [RDX],AL`: about
  17 instructions per copied byte. The word (N2.71/N2.80) and line (N2.82)
  readers were already register-cursor scanners, but raw byte chunks were not.
- The change: inside `if self._optimize_operands:` the helper keeps the whole
  copy in registers — `R8` = destination cursor (`buf + n`), `R9` = destination
  end (`buf + want`), `RSI` = stdin cursor, `RDX` = stdin buffer end; `RCX` /
  `R10` are per-chunk scratch. `R8`–`R10` survive `stdin_getc`, so no
  destination state is reloaded after a refill. Each loop turn computes
  `need = R9 - R8` (finish at `<= 0`) and `avail = RDX - RSI` (refill at
  `<= 0`), takes `min(need, avail)` with `CMP`/`CMOVB`, and copies that run
  with one `REP MOVSB` (`RDI` is loaded from `R8` only around the copy). A
  64 KiB stdin refill is consumed with one call to `stdin_getc`; its
  already-consumed first byte is handed back to the buffer by `DEC RSI` after
  reloading the cursor word, so the whole refill is copied.
- Contract preserved exactly: `flush_stdout` still runs first; `want > cap`
  still faults `OUT_OF_RANGE` (exit 67) before touching stdin; `want == 0`
  returns `(0, false)` without consuming input; EOF with no byte read is
  `(0, true)` with `eof=` or the exit-67 EOF fault; a partial read returns its
  count with `done=false`; the `.bss` cursor hand-off for following
  bytes/word/line reads is the same. On the EOF path `stdin_getc` clobbers
  `RSI`, so the helper reloads the cursor word (stored just before the call)
  before finishing; the existing 64 KiB refill test caught this. The original
  per-byte loop stays below the gated fast path for a disabled Linux gate.
- Disassembly, fast copy loop (12 instructions + `REP MOVSB`, was ~17 per
  byte):

      MOV RCX, R9 ; SUB RCX, R8 ; JBE finish
      MOV R10, RDX ; SUB R10, RSI ; JBE refill
      CMP R10, RCX ; CMOVB RCX, R10 ; MOV RDI, R8 ; REP MOVSB ; MOV R8, RDI ; JMP loop

- Size: `chunkread256` `.text` 738 -> **821 B** (+83), `.data` 82 B unchanged,
  ELF 1,210 -> **1,290 B** (+80); `chunkread4096` `.text` 740 -> **823 B**
  (+83), `.data` 82 B unchanged, ELF 1,210 -> **1,290 B** (+80). Static path
  estimate for a 16 MiB input: ~285.2 M instructions in the old per-byte loop
  (16,777,216 x 17) become ~49 K copy-loop instructions + 256 refills in
  4 KiB chunks (~2.2 M helper/main instructions in 256-byte chunks, 65,536
  chunks) — the copy itself runs in `REP MOVSB`.

### 92.1 Evidence (PR #638, merged `1cf67fb`; timing base `197221fe`)

- Microbench: `chunkread256` / `chunkread4096` — 16 MiB of deterministic
  binary stdin (`bytes((i*73+11)&0xFF)`), `<read into="buf" count="n"
  mode="bytes" want="256|4096" eof="done">` in a loop counting chunks and
  bytes and folding `buf[0] + buf[n-1]` mod 65536 (so no read is dead); both
  programs are byte-identical apart from the two constants. Same VM (4-vCPU
  AMD EPYC 9R45, Linux 6.12.123-guest-1.2), 5 warmups + **101
  ABBA-interleaved paired trials**, child CPU time (`ru_utime + ru_stime` via
  `wait4`); stdout sha256 identical base and candidate (`chunkread256` ->
  `7818d0d39fe2…`, `chunkread4096` -> `dc8b408eddc8…`, rc=0). Ratio =
  candidate / base median; paired = median of per-pair ratios; base = `main`
  `197221fe`.

| session | workload | base median (IQR) ms | N2.84 median (IQR) ms | ratio | paired | candidate faster |
|---|---:|---:|---:|---:|---:|---:|
| 1 | `chunkread256` — **changed** | 19.575 (19.154–19.936) | **2.794 (2.642–3.168)** | **0.1427** | **0.1430** | **101/101** |
| 1 | `chunkread4096` — **changed** | 19.352 (18.933–19.675) | **2.285 (2.097–2.495)** | **0.1181** | **0.1195** | **101/101** |
| 2 | `chunkread256` — **changed** | 20.544 (20.015–20.969) | **3.215 (2.943–3.380)** | **0.1565** | **0.1538** | **101/101** |
| 2 | `chunkread4096` — **changed** | 19.321 (18.972–19.696) | **2.153 (1.960–2.429)** | **0.1114** | **0.1124** | **101/101** |
| self | `chunkread256` base vs base | 19.931 | 19.806 | 0.9937 | 0.9954 | 31/51 |
| self | `chunkread4096` base vs base | 18.678 | 18.947 | 1.0144 | 1.0124 | 14/51 |

  **Two independent 101-pair sessions: `chunkread256` about 6.4–7.0× faster
  and `chunkread4096` about 8.5–9.0× faster; candidate faster in 101/101
  pairs in every session.**
- NOP-alignment shift check (0–15 byte `0x90` slides prepended to `.text`
  with labels/fixups shifted; stdout hash unchanged at every shift), 11 ABBA
  pairs per shift: candidate faster at **all 16 shifts** for both workloads
  (`chunkread256` ratios 0.1288–0.1621, 11/11 pairs at every shift;
  `chunkread4096` ratios 0.1038–0.1404, 11/11 pairs at every shift).
- Other workloads: all five committed `benchmarks/linux/` workloads (`sieve`,
  `tiny-cpu`, `wordcount`, `fizzbuzz`, `bytes-upper-loop`) are
  **byte-identical** ELFs, and a 51-pair control pass measured only the noise
  floor (`sieve` 1.0104/1.0094, `tiny-cpu` 1.0099/1.0085, `wordcount`
  0.9978/1.0057, `fizzbuzz` 0.9946/0.9942, `bytes-upper-loop`
  1.0212/1.0099).
- Correctness: new `tests/test_native_read_bytes_fast_n284.py` — **13 tests**
  (4 encoding / boundary, 9 execution): fast-loop and refill byte encodings,
  ungated Linux gate keeps the per-byte loop, word/line readers and
  Ring3/kernel never emit the fast path (mock refusal), want sequences vs the
  Python model (want 0, 1, < cap, == cap, > cap; EOF before/after content;
  `allow_eof` off), want 0 then positive consumes nothing, exact 64 KiB refill
  boundaries (65,536 / 65,537 / 153,600 / cap=65536 / cap=7 want=3 across
  refills), piped short reads (204,800 bytes through a pipe), all 256 byte
  values across refills echoed unchanged, `want > cap` faults before
  consuming, cursor hand-off bytes -> line -> bytes -> word,
  `chunkread256`/`chunkread4096` microbench over 1 MiB + 17 bytes, and
  `htmlk.py run --native --json`. Every execution probe is also compared with
  the generated-C build (`gcc -std=c11 -O2`) when gcc is present.
- `pytest tests/test_native*.py -q`: **1,183 passed, 7 skipped, 2,485
  subtests passed** (same environment as base; no new failures).
  `tests/test_read_bytes.py` **33 passed** unchanged (its pinned legacy
  line-program hash `708f6ed9...` still matches). `python3
  scripts/test_native_linux.py`: **ALL NATIVE PROOFS PASS**;
  `scripts/test_native_fuzz.py --cases 250 --seed 20270103`: 250 compared,
  0 refused; `scripts/test_native_frame_order.py --cases 60`: PASS.
- Targeted differential fuzz (not committed), two seeds × 3,624 native-vs-C
  comparisons (308 generated `<read mode="bytes">` programs each, plus 8
  refill-boundary programs × 3 inputs up to 131,589 bytes): **7,248
  compared, 0 refused, 0 mismatches** (exit-67 fault markers included).
- Artifact byte identity vs base `main` `1dc6f51`: Linux `examples/**` +
  `benchmarks/linux/**` **89/89 identical** (69 compiled + 20 refused, errors
  identical); Ring3 **84/84 identical**; kernel **84/84 identical**;
  `benchmarks/compute/**` **14/14 identical**. No committed example or
  benchmark uses `mode="bytes"`, so only programs using it change binary.
- PR local: `python3 .agents/check_standards.py .` PASS; `scripts/check_docs.py`
  OK; `scripts/roadmap.py --check` valid; `scripts/agent_feature_map.py
  validate` 48 features; `git diff --check` clean.
- PR #638 CI on head `746e6585`: 17 checks — 12 passed, 4 skipped, 1 neutral,
  0 failed; `Full compiler, kernel, and site validation` run `53319786860`
  (job `165125732128`) success (16m 40s).
- Baseline: the #638 timing base `main` `197221fe` already includes N2.83
  (#621, `caf5ba2`, an ancestor); the rebase onto `1dc6f51` touches no
  `compiler/` file and leaves all five benchmark ELFs byte-identical, so no
  chained cumulative claim is made here.

### 92.2 Not claimed

- No GCC ratio and no cross-host timing; measured on one VM on one host. No
  timing change for the five committed benchmarks (byte-identical); the
  measured workloads are the `chunkread` microbench that mirrors the
  `linecount` probes of N2.82. `read_line` truncated/cut scanner and
  `read_arg` are unchanged.
- Rejected second candidate (measured, not merged): home the `wordcount`
  loop's `n` binding in `R15` (counting the loop's `<read count>` writes in
  the home's heat). Both ABBA sessions won ~2 % (51-pair ratio 0.9795, paired
  0.9832, 43/51; 101-pair ratio 0.9799, paired 0.9813, 77/101), but the
  16-offset NOP-shift sweep was slower at shifts 9–15 (7 of 16, ratios
  0.998–1.019) and the change altered 7 example binaries and needed a
  pinned-test update (`LEGACY_LINE_HASH`), so it was reverted. The
  `tiny-cpu` caller-saved home / `MOVZX` candidate had already been rejected
  in N2.83.
- QEMU Ring3/kernel boot gates were not run in the PR #638 sandbox; CI
  full-validation ran them (run `53319786860` success). Browser and physical
  hardware evidence: NOT RUN.
- No `docs/` change was inside PR #638; this section is the docs sync.
